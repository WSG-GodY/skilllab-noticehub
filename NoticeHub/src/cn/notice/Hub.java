package cn.notice;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PreDestroy;
import org.h2.jdbcx.JdbcConnectionPool;
import org.quartz.*;
import org.quartz.impl.StdSchedulerFactory;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration;
import org.springframework.core.env.Environment;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;

import java.io.File;
import java.io.IOException;
import java.net.URI;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.time.*;
import java.time.format.DateTimeParseException;
import java.util.*;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.AtomicInteger;

@SpringBootApplication(exclude = DataSourceAutoConfiguration.class)
@RestController
public class Hub {
    final JdbcConnectionPool db;
    final JdbcTemplate sql;
    final TransactionTemplate tx;
    final Scheduler scheduler;
    final AtomicInteger injectFailure;
    final URI check;
    final int timeout;
    final HttpClient http = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
        .connectTimeout(Duration.ofSeconds(1)).build();
    final Semaphore slots = new Semaphore(3);
    final ObjectMapper mapper = new ObjectMapper();
    final Set<String> programs = Set.of("seed","innovation","joint");
    static final String DRILL="delivery_drill";
    static final int MAX_ATTEMPTS=5;

    public static void main(String[] args) {
        SpringApplication app = new SpringApplication(Hub.class);
        app.setDefaultProperties(Map.of("server.address","127.0.0.1","server.port","18762","spring.web.resources.static-locations",new File("./web/").toURI().toString(),
            "server.tomcat.threads.max","24","spring.main.banner-mode","off",
            "spring.jmx.enabled","false","spring.main.register-shutdown-hook","true"));
        app.run(args);
    }

    public Hub(Environment env) throws Exception {
        String path = new File(env.getProperty("hub.db","./data/hub")).getAbsolutePath();
        if(path.contains(";")) throw new IllegalArgumentException("Invalid DB path");
        check = URI.create(env.getProperty("hub.review-url","http://127.0.0.1:18761/api/reviews"));
        if (!"http".equals(check.getScheme()) || !"127.0.0.1".equals(check.getHost()))
            throw new IllegalArgumentException("Review endpoint must be loopback only");
        timeout=env.getProperty("hub.timeout",Integer.class,2500);
        db=JdbcConnectionPool.create("jdbc:h2:file:"+path+";WRITE_DELAY=0;DB_CLOSE_ON_EXIT=FALSE;LOCK_TIMEOUT=12000","sa","");
        db.setMaxConnections(28);
        sql=new JdbcTemplate(db);
        tx=new TransactionTemplate(new DataSourceTransactionManager(db));
        sql.execute("CREATE TABLE IF NOT EXISTS projects(p VARCHAR PRIMARY KEY,rev INT NOT NULL)");
        for(String p:programs)
            sql.update("INSERT INTO projects SELECT ?,0 WHERE NOT EXISTS (SELECT 1 FROM projects WHERE p=?)",p,p);
        sql.update("INSERT INTO projects SELECT ?,0 WHERE NOT EXISTS (SELECT 1 FROM projects WHERE p=?)",DRILL,DRILL);
        sql.execute("CREATE TABLE IF NOT EXISTS subs(p VARCHAR,uid VARCHAR,PRIMARY KEY(p,uid))");
        sql.execute("""
            CREATE TABLE IF NOT EXISTS notices(p VARCHAR, rev INT, title VARCHAR NOT NULL,
                deadline VARCHAR NOT NULL, old_deadline VARCHAR, PRIMARY KEY(p,rev))
            """);
        sql.execute("""
            CREATE TABLE IF NOT EXISTS outbox(p VARCHAR,rev INT,uid VARCHAR,
                state VARCHAR NOT NULL DEFAULT 'PENDING',due BIGINT DEFAULT 0,tries INT DEFAULT 0,
                PRIMARY KEY(p,rev,uid))
            """);
        sql.execute("CREATE INDEX IF NOT EXISTS idx_due ON outbox(state,due)");
        sql.execute("ALTER TABLE outbox ADD COLUMN IF NOT EXISTS reason VARCHAR(48)");
        sql.execute("ALTER TABLE outbox ADD COLUMN IF NOT EXISTS round_no INT NOT NULL DEFAULT 0");
        sql.execute("ALTER TABLE outbox ADD COLUMN IF NOT EXISTS failures INT NOT NULL DEFAULT 0");
        sql.execute("ALTER TABLE outbox ADD COLUMN IF NOT EXISTS touched BIGINT NOT NULL DEFAULT 0");
        sql.execute("CREATE INDEX IF NOT EXISTS idx_outbox_activity ON outbox(state,touched DESC)");
        sql.execute("CREATE TABLE IF NOT EXISTS inbox(uid VARCHAR,p VARCHAR,rev INT, PRIMARY KEY(uid,p,rev))");
        sql.execute("ALTER TABLE inbox ADD COLUMN IF NOT EXISTS entry_id BIGINT GENERATED ALWAYS AS IDENTITY");
        sql.execute("ALTER TABLE inbox ADD COLUMN IF NOT EXISTS received_at BIGINT");
        // Upgrade pre-pagination inboxes before starting the dispatcher.
        sql.update("""
            UPDATE inbox i SET received_at=COALESCE((SELECT touched FROM outbox o
                WHERE o.uid=i.uid AND o.p=i.p AND o.rev=i.rev),0)
            WHERE received_at IS NULL
            """);
        sql.execute("CREATE INDEX IF NOT EXISTS idx_inbox_page ON inbox(uid,received_at DESC,entry_id DESC)");
        sql.execute("CREATE INDEX IF NOT EXISTS idx_inbox_head ON inbox(uid,entry_id DESC)");
        injectFailure = new AtomicInteger(env.getProperty("hub.fail-first",Integer.class,0));
        Properties cfg=new Properties();
        cfg.setProperty("org.quartz.scheduler.instanceName","NoticeHub");
        cfg.setProperty("org.quartz.threadPool.threadCount","2");
        cfg.setProperty("org.quartz.scheduler.skipUpdateCheck","true");
        scheduler=new StdSchedulerFactory(cfg).getScheduler();
        scheduler.getContext().put("hub",this);
        long tick=env.getProperty("hub.tick",Long.class,300L);
        scheduler.scheduleJob(JobBuilder.newJob(Dispatch.class).withIdentity("delivery").build(),
            TriggerBuilder.newTrigger().startAt(new Date(System.currentTimeMillis()+tick))
                .withSchedule(SimpleScheduleBuilder.simpleSchedule()
                    .withIntervalInMilliseconds(tick).repeatForever().withMisfireHandlingInstructionNextWithExistingCount())
                .build());
        scheduler.start();
    }

    @PreDestroy public void close() throws SchedulerException {
        scheduler.shutdown(true);
        db.dispose();
    }
    static ResponseEntity<?> response(int code,Object... kv){
        Map<String,Object> body=new LinkedHashMap<>();
        for(int i=0;i<kv.length;i+=2)body.put((String)kv[i],kv[i+1]);
        return ResponseEntity.status(code).body(body);
    }
    int lock(String p) {
        return sql.queryForObject("SELECT rev FROM projects WHERE p=? FOR UPDATE",Integer.class,p);
    }
    @GetMapping("/health")
    public Object health()throws SchedulerException{
        return Map.of("ok",scheduler.isStarted(),"pending",sql.queryForObject(
            "SELECT COUNT(*) FROM outbox WHERE state='PENDING'",Integer.class),
            "dead",sql.queryForObject("SELECT COUNT(*) FROM outbox WHERE state='DEAD'",Integer.class));
    }
    @GetMapping("/api/projects/{user}")
    public Object catalog(@PathVariable("user") String user) {
        return sql.query("""
            SELECT a.p,a.rev,b.title,b.deadline,s.uid FROM projects a
            LEFT JOIN notices b ON a.p=b.p AND a.rev=b.rev
            LEFT JOIN subs s ON s.p=a.p AND s.uid=?
            WHERE a.p<>? ORDER BY a.p
            """,(r,i)->Map.of("program",r.getString(1),"version",r.getInt(2),
                    "title",Objects.toString(r.getString(3),""),
                    "deadline",Objects.toString(r.getString(4),""),
                    "subscribed",r.getString(5)!=null),user,DRILL);
    }
    @DeleteMapping("/api/subscriptions/{program}/{user}")
    public ResponseEntity<?> unsubscribe(@PathVariable("program") String p,@PathVariable("user") String user) {
        if(!programs.contains(p)||!user.matches("[a-zA-Z0-9_-]{1,48}"))return response(400,"error","invalid subscription");
        return tx.execute(s->{
            lock(p);
            sql.update("DELETE FROM subs WHERE p=? AND uid=?",p,user);
            return response(200,"program",p,"user",user);
        });
    }

    @PostMapping("/api/subscriptions")
    public ResponseEntity<?> subscribe(@RequestBody JsonNode data) {
        String p=data.path("program").asText(""), user=data.path("user").asText("");
        if(!programs.contains(p)||!user.matches("[a-zA-Z0-9_-]{1,48}"))
            return response(400,"error","invalid subscription");
        return tx.execute(s->{
            lock(p); // Establish a common cut-off for subscription and publication.
            sql.update("MERGE INTO subs(p,uid) KEY(p,uid) VALUES(?,?)",p,user);
            return response(200,"program",p,"user",user);
        });
    }

    @PostMapping("/api/notices")
    public ResponseEntity<?> publish(@RequestBody JsonNode data) {
        String p=data.path("program").asText(""), title=data.path("title").asText("").strip();
        String deadline=data.path("deadline").asText("");
        int rev=data.path("version").asInt(0);
        if(!programs.contains(p)||!data.path("version").isInt()||rev<=0 ||
           !data.path("title").isTextual()||title.isBlank()||title.length()>200)
            return response(400,"error","invalid notice");
        try{LocalDate.parse(deadline);}
        catch(DateTimeParseException e){return response(400,"error","invalid deadline");}
        return tx.execute(s->{
            int current=lock(p);
            if(rev<current)return response(409,"error","stale","current",current);
            String old=null;
            boolean changed=true;
            if(current>0) {
                Map<String,Object> prev=sql.queryForMap("SELECT title,deadline FROM notices WHERE p=? AND rev=?",p,current);
                old=(String)prev.get("deadline");
                changed=!(deadline.equals(old)&&title.equals(prev.get("title")));
                if(rev==current)return changed?response(409,"error","version conflict"):
                    response(200,"status","duplicate","enqueued",0);
            }
            sql.update("INSERT INTO notices VALUES(?,?,?,?,?)",p,rev,title,deadline,old);
            sql.update("UPDATE projects SET rev=? WHERE p=?",rev,p);
            // Version and subscription snapshot commit together. Subscribers joining later see only future changes.
            int count=changed ? sql.update("INSERT INTO outbox(p,rev,uid) SELECT p,?,uid FROM subs WHERE p=?",rev,p):0;
            return response(201,"status",changed?"published":"unchanged","enqueued",count);
        });
    }

    static final String INBOX_SELECT="""
            SELECT i.p,i.rev,n.title,n.deadline,n.old_deadline,o.tries+o.failures,i.received_at,i.entry_id FROM inbox i
            JOIN notices n ON i.p=n.p AND i.rev=n.rev
            JOIN outbox o ON o.p=i.p AND o.rev=i.rev AND o.uid=i.uid
            WHERE i.uid=?
            """;
    record Mail(String program,int version,String title,String deadline,String previousDeadline,int attempts) {}
    record Entry(Mail mail,long received,long id) {}
    List<Entry> entries(String suffix,Object... args) {
        return sql.query(INBOX_SELECT+suffix,(r,i)->new Entry(
            new Mail(r.getString(1),r.getInt(2),r.getString(3),r.getString(4),
                Objects.toString(r.getString(5),""),r.getInt(6)),r.getLong(7),r.getLong(8)),args);
    }
    record Cursor(long head,long received,long id) {
        String encode(String user) {
            String token="v1:"+user+":"+head+":"+received+":"+id;
            return Base64.getUrlEncoder().withoutPadding().encodeToString(token.getBytes(StandardCharsets.UTF_8));
        }
        static Cursor decode(String user,String token) {
            if(token.length()>160) throw new IllegalArgumentException();
            String[] fields=new String(Base64.getUrlDecoder().decode(token),StandardCharsets.UTF_8).split(":",-1);
            if(fields.length!=5 || !fields[0].equals("v1") || !fields[1].equals(user))
                throw new IllegalArgumentException();
            Cursor c=new Cursor(Long.parseLong(fields[2]),Long.parseLong(fields[3]),Long.parseLong(fields[4]));
            if(c.id<1 || c.id>c.head || c.received<0 || !c.encode(user).equals(token))
                throw new IllegalArgumentException();
            return c;
        }
    }
    @GetMapping("/api/inbox/{user}")
    public Object inbox(@PathVariable("user") String user,
                        @RequestParam(value="limit",required=false) String limit,
                        @RequestParam(value="cursor",required=false) String token) {
        if(limit==null && token==null) {
            var legacy=entries(" ORDER BY i.p,i.rev DESC",user);
            return Map.of("user",user,"items",legacy.stream().map(Entry::mail).toList());
        }
        if(!user.matches("[a-zA-Z0-9_-]{1,48}") || (limit!=null && !limit.matches("[1-9]|[1-9][0-9]|100")))
            return response(400,"error","invalid user or limit");
        int size=limit==null?10:Integer.parseInt(limit);
        Cursor cursor;
        try { cursor=token==null?null:Cursor.decode(user,token); }
        catch(IllegalArgumentException e) {return response(400,"error","invalid cursor");}
        // A single Quartz dispatcher commits appends serially. Freeze its watermark even if
        // the wall clock moves backwards or a delayed retry delivers an older version.
        long head=cursor!=null?cursor.head:Objects.requireNonNullElse(sql.query(
            "SELECT entry_id FROM inbox WHERE uid=? ORDER BY entry_id DESC LIMIT 1",
            r->r.next()?r.getLong(1):0L,user),0L);
        String order=" ORDER BY i.received_at DESC,i.entry_id DESC LIMIT ?";
        List<Entry> rows=cursor==null
            ?entries(" AND i.entry_id<=?"+order,user,head,size+1)
            :entries(" AND i.entry_id<=? AND (i.received_at,i.entry_id)<(?,?)"+order,
                user,head,cursor.received,cursor.id,size+1);
        String next=null;
        if(rows.size()>size) {
            Entry last=rows.get(size-1);
            next=new Cursor(head,last.received,last.id).encode(user);
        }
        return response(200,"user",user,"items",rows.stream().limit(size).map(Entry::mail).toList(),
            "snapshot",Long.toString(head),"nextCursor",next);
    }

    /** A separate notice series exercises the real dispatcher without disturbing subscriptions. */
    @PostMapping("/api/delivery/drill")
    public ResponseEntity<?> drill(@RequestBody JsonNode data) {
        String user=data.path("user").asText("");
        if (!user.matches("[a-zA-Z0-9_-]{1,48}")) return response(400,"error","invalid user");
        return tx.execute(s->{
            int rev=lock(DRILL)+1;
            if (sql.queryForObject("SELECT COUNT(*) FROM outbox WHERE p=? AND uid=? AND state<>'DONE'",Integer.class,DRILL,user)>0)
                return response(409,"error","drill in progress");
            sql.update("UPDATE projects SET rev=? WHERE p=?",rev,DRILL);
            sql.update("INSERT INTO notices VALUES(?,?,?,?,NULL)",DRILL,rev,"投递恢复演练 · 第 "+rev+" 次","2027-03-10");
            sql.update("INSERT INTO outbox(p,rev,uid,touched) VALUES(?,?,?,?)",DRILL,rev,user,System.currentTimeMillis());
            return response(201,"program",DRILL,"user",user,"version",rev,"round",0);
        });
    }
    record Delivery(String program,int version,String user,String title,String state,int tries,
                    int round,int attempts,String reason,long touched) {}
    @GetMapping("/api/delivery")
    public Object deliveries() {
        return sql.query("""
            SELECT o.p,o.rev,o.uid,n.title,o.state,o.tries,o.round_no,
                   o.tries+o.failures,o.reason,o.touched
            FROM outbox o JOIN notices n ON n.p=o.p AND n.rev=o.rev
            WHERE o.state='DEAD' OR (o.state='PENDING' AND (o.tries>0 OR o.round_no>0 OR o.p=?))
                  OR (o.state='DONE' AND o.round_no>0)
            ORDER BY CASE o.state WHEN 'DEAD' THEN 0 WHEN 'PENDING' THEN 1 ELSE 2 END,
                     o.touched DESC,o.rev DESC,o.uid
            LIMIT 50
            """,(r,i)->new Delivery(r.getString(1),r.getInt(2),r.getString(3),r.getString(4),
                r.getString(5),r.getInt(6),r.getInt(7),r.getInt(8),r.getString(9),r.getLong(10)),DRILL);
    }
    @PostMapping("/api/delivery/redrive")
    public ResponseEntity<?> redrive(@RequestBody JsonNode data) {
        String p=data.path("program").asText(""), user=data.path("user").asText("");
        int rev=data.path("version").asInt(), round=data.path("round").asInt();
        if ((!programs.contains(p)&&!DRILL.equals(p))||!user.matches("[a-zA-Z0-9_-]{1,48}")||
           !data.path("version").isInt()||rev<1||!data.path("round").isInt()||round<0)
            return response(400,"error","invalid delivery");
        // One SQL compare-and-set claims a DEAD generation, including after a later cycle goes DEAD again.
        int n=sql.update("""
            UPDATE outbox SET state='PENDING',due=0,failures=failures+tries,tries=0,
                   round_no=round_no+1,touched=?
            WHERE p=? AND rev=? AND uid=? AND state='DEAD' AND round_no=?
            """,System.currentTimeMillis(),p,rev,user,round);
        return n==1 ? response(202,"status","accepted","round",round+1)
                    : response(409,"error","stale delivery");
    }

    @DisallowConcurrentExecution
    public static class Dispatch implements Job {
        public void execute(JobExecutionContext context) throws JobExecutionException {
            try { ((Hub)context.getScheduler().getContext().get("hub")).drain(); }
            catch (Exception e){throw new JobExecutionException(e);}
        }
    }

    record Pending(String p,int rev,String user,int tries,int round) {}
    static class SimulatedFailure extends RuntimeException {}
    void drain(){
        List<Pending> batch=sql.query("""
             SELECT p,rev,uid,tries,round_no FROM outbox WHERE state='PENDING' AND due<=?
             ORDER BY due,p,rev,uid LIMIT 100
             """,(r,i)->new Pending(r.getString(1),r.getInt(2),r.getString(3),r.getInt(4),r.getInt(5)),System.currentTimeMillis());
        for (Pending row:batch) {
            try {
                tx.executeWithoutResult(s->{
                    sql.update("MERGE INTO inbox(uid,p,rev,received_at) KEY(uid,p,rev) VALUES(?,?,?,?)",
                        row.user,row.p,row.rev,System.currentTimeMillis());
                    if ((DRILL.equals(row.p)&&row.round==0)||injectFailure.getAndUpdate(n->n>0?n-1:0)>0)
                        throw new SimulatedFailure();
                    int changed=sql.update("""
                        UPDATE outbox SET state='DONE',tries=tries+1,touched=?
                        WHERE p=? AND rev=? AND uid=? AND state='PENDING' AND round_no=? AND tries=?
                        """,System.currentTimeMillis(),row.p,row.rev,row.user,row.round,row.tries);
                    if(changed!=1)s.setRollbackOnly();
                });
            } catch(RuntimeException ex) {
                String reason=ex instanceof SimulatedFailure?"SIMULATED_ROLLBACK":"DELIVERY_ERROR";
                long now=System.currentTimeMillis();
                sql.update("""
                    UPDATE outbox SET state=?,tries=tries+1,due=?,reason=?,touched=?
                    WHERE p=? AND rev=? AND uid=? AND state='PENDING' AND round_no=? AND tries=?
                    """,row.tries+1>=MAX_ATTEMPTS?"DEAD":"PENDING",now+(250L<<row.tries),reason,now,
                    row.p,row.rev,row.user,row.round,row.tries);
            }
        }
    }

    // No profile stored, no automatic background transfer to a model.
    @PostMapping("/api/reviews")
    public ResponseEntity<?> review(@RequestBody JsonNode payload) {
        String p=payload.path("program").asText("");
        if(!programs.contains(p)||!payload.path("profile").isObject())
            return response(400,"error","invalid profile or program");
        if(!slots.tryAcquire())return response(429,"retryable",true,"error","review busy");
        try {
            HttpRequest req=HttpRequest.newBuilder(check).timeout(Duration.ofMillis(timeout))
                .header("Content-Type","application/json")
                .POST(HttpRequest.BodyPublishers.ofString(payload.toString())).build();
            HttpResponse<String> reply=http.send(req,HttpResponse.BodyHandlers.ofString());
            int code=reply.statusCode();
            if(code>=500)return degraded();
            JsonNode body=mapper.readTree(reply.body());
            if(body==null||!body.isObject())return degraded();
            return ResponseEntity.status(code).body(body);
        } catch(IOException ex) { return degraded(); }
          catch(InterruptedException ex) { Thread.currentThread().interrupt();return degraded(); }
        finally { slots.release(); }
    }
    ResponseEntity<?> degraded(){
        return response(503,"retryable",true,"error","Review unavailable. Subscriptions are unaffected.");
    }
}

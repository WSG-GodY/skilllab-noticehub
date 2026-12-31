"""Fetch pinned dependencies from Maven Central and verify their local checksums."""
import urllib.request, hashlib, time, concurrent.futures
from pathlib import Path
base=Path(__file__).resolve().parent
lib=base/'lib'
lib.mkdir(exist_ok=True)
deps=[
 ('org.springframework.boot','3.5.11','spring-boot spring-boot-autoconfigure'),
 ('org.springframework','6.2.16','spring-core spring-jcl spring-context spring-beans spring-expression spring-web spring-webmvc spring-aop spring-jdbc spring-tx'),
 ('org.apache.tomcat.embed','10.1.52','tomcat-embed-core tomcat-embed-el tomcat-embed-websocket'),
 ('org.quartz-scheduler','2.5.1','quartz'),
 ('jakarta.annotation','2.1.1','jakarta.annotation-api'),
 ('jakarta.transaction','2.0.1','jakarta.transaction-api'),
 ('org.slf4j','2.0.17','slf4j-api slf4j-simple'),
 ('io.micrometer','1.15.9','micrometer-observation micrometer-commons'),
 ('com.fasterxml.jackson.datatype','2.21.1','jackson-datatype-jsr310 jackson-datatype-jdk8'),
 ('com.fasterxml.jackson.core','2.21.1','jackson-databind jackson-core'),
 ('com.fasterxml.jackson.core','2.21','jackson-annotations'),
 ('com.h2database','2.3.232','h2')]
items=[(group,version,name) for group,version,names in deps for name in names.split()]

checks={line.split()[1]:line.split()[0] for line in (base/'jar-sha256.txt').read_text(encoding='ascii').splitlines()}
def download(item):
    group,version,name=item
    jar=f"{name}-{version}.jar"
    target=lib/jar
    if target.is_file():
        if hashlib.sha256(target.read_bytes()).hexdigest()!=checks[jar]:
            raise ValueError(f"Check existing {jar} before retrying.")
        return
    url=f"https://repo.maven.apache.org/maven2/{group.replace('.', '/')}/{name}/{version}/{jar}"
    for i in range(3):
        try:
            with urllib.request.urlopen(url,timeout=40) as resp:
                body=resp.read()
            if hashlib.sha256(body).hexdigest()!=checks[jar]:
                raise ValueError(f"{jar} checksum mismatch")
            target.write_bytes(body)
            print("Downloaded",jar,flush=True)
            return
        except OSError:
            if i==2: raise
            time.sleep(i+1)
with concurrent.futures.ThreadPoolExecutor(5) as pool:
    list(pool.map(download,items))
print(len(items),'jars verified')

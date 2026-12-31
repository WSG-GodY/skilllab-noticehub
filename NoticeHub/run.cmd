@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist lib\spring-boot-3.5.11.jar (
 echo Run python fetch_lib.py first.
 exit /b 1
)
if not exist build mkdir build
javac -parameters --release 17 -encoding UTF-8 -cp "lib/*" -d build src\cn\notice\Hub.java || exit /b 1
java -Dfile.encoding=UTF-8 -cp "build;lib/*" cn.notice.Hub %*

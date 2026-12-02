"""지원자 Java 코드를 로컬에서 실행한다 (TRD CT-20·26의 테스트용 구현).

- 코드는 한 번만 컴파일하고(같은 코드는 캐시), JVM 하나에서 케이스를 연달아 실행한다.
  케이스마다 JVM을 새로 띄우면 시작에만 0.5초 안팎씩 들기 때문이다.
- 케이스마다 새 클래스로더로 Main/Solution을 다시 읽는다. static 변수가 이전 케이스의 값을 들고 있지 않게 하기 위해서다.
- 케이스 하나가 (제한 + 2초) 안에 끝나지 않으면 TLE로 적고 JVM을 끝낸다. 서버가 다음 케이스부터 새 JVM으로 이어 간다.
- 정답 비교는 하지 않는다. 출력·오류·시간만 돌려주고, 판정은 브라우저가 Python과 같은 규칙으로 한다.

주의: 지원자 코드가 이 PC에서 그대로 실행된다 (파일·네트워크 제한 없음). 혼자 테스트할 때만 쓰고,
실제 서비스에서는 이 모듈의 subprocess 실행 부분을 Docker 샌드박스로 바꾼다.
"""
import base64
import hashlib
import os
import pathlib
import re
import shutil
import subprocess

from .proc import stream_run

HERE = pathlib.Path(__file__).resolve().parent
CACHE = HERE.parent / "cache" / "java"
def _find_jdk():
    """JAVA_HOME이 있으면 그 bin을, 없으면 PATH의 javac를 쓴다. java는 항상 javac와 같은 폴더의 것을 쓴다 (버전 충돌 방지)."""
    home = os.environ.get("JAVA_HOME")
    cands = [pathlib.Path(home) / "bin" / ("javac.exe" if os.name == "nt" else "javac")] if home else []
    w = shutil.which("javac")
    if w:
        cands.append(pathlib.Path(w))
    for c in cands:
        if c.exists():
            j = c.with_name("java.exe" if os.name == "nt" else "java")
            return str(c), (str(j) if j.exists() else shutil.which("java"))
    return None, None


JAVAC, JAVA = _find_jdk()
STACK_MB = 512


def _jdk_tag():
    """컴파일 결과 캐시를 JDK마다 따로 둔다 (11-08: JDK 21로 만든 Runner.class를 JDK 17이 읽어 UnsupportedClassVersionError).
    javac 경로 + javac 버전으로 폴더 이름을 정한다. JDK를 바꾸면 새 폴더에서 다시 컴파일한다."""
    if not JAVAC:
        return "nojdk"
    try:
        r = subprocess.run([JAVAC, "-version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        ver = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
    except Exception:  # noqa
        ver = [""]
    return "jdk-" + hashlib.sha256((JAVAC + "\0" + ver[0]).encode()).hexdigest()[:10]


JCACHE = CACHE / _jdk_tag()

RUNNER = r'''import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.function.Function;

public class Runner {
    static volatile int cur = -1;
    static volatile ByteArrayOutputStream curBuf;
    static volatile long curT0;
    static PrintStream realOut;
    // args: solDir casesFile startIndex limitMs
    public static void main(String[] a) throws Exception {
        URL sol = Paths.get(a[0]).toUri().toURL();
        List<String> cases = Files.readAllLines(Paths.get(a[1]), StandardCharsets.UTF_8);
        int start = Integer.parseInt(a[2]);
        long limit = Long.parseLong(a[3]);
        realOut = System.out;
        InputStream realIn = System.in;
        // 지원자 코드가 System.exit()를 부르면 JVM이 끝나기 전에 그 케이스의 출력을 내보낸다
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            int k = cur;
            if (k < 0) return;
            try { emit(realOut, k, "EXIT", (System.nanoTime() - curT0) / 1e6, curBuf.toString("UTF-8"), ""); } catch (Exception e) {}
        }));
        Base64.Decoder dec = Base64.getDecoder();
        for (int i = start; i < cases.size(); i++) {
            byte[] in = dec.decode(cases.get(i).trim());
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            PrintStream ps = new PrintStream(buf, true, "UTF-8");
            URLClassLoader cl = new URLClassLoader(new URL[]{sol}, Runner.class.getClassLoader());
            @SuppressWarnings("unchecked")
            Function<String, String> f = (Function<String, String>) cl.loadClass("Entry").getDeclaredConstructor().newInstance();
            String[] ret = new String[1];
            Throwable[] th = new Throwable[1];
            String text = new String(in, StandardCharsets.UTF_8);
            System.setIn(new ByteArrayInputStream(in));
            System.setOut(ps);
            Thread t = new Thread(null, () -> {
                try { ret[0] = f.apply(text); } catch (Throwable e) { th[0] = e; }
            }, "solution", STACK_MB << 20);
            t.setDaemon(true);
            long t0 = System.nanoTime();
            curBuf = buf; curT0 = t0; cur = i;
            t.start();
            t.join(limit + 2000);
            cur = -1;
            double ms = (System.nanoTime() - t0) / 1e6;
            System.setOut(realOut);
            System.setIn(realIn);
            if (t.isAlive()) {
                emit(realOut, i, "HANG", ms, "", "");
                realOut.flush();
                System.exit(3);
            }
            ps.flush();
            String out = ret[0] != null ? ret[0] : buf.toString("UTF-8");
            if (th[0] != null) {
                Throwable e = th[0];
                while (e.getClass() == RuntimeException.class && e.getCause() != null) e = e.getCause();
                StringWriter sw = new StringWriter();
                e.printStackTrace(new PrintWriter(sw));
                emit(realOut, i, "RE", ms, out, sw.toString());
            } else {
                emit(realOut, i, "OK", ms, out, "");
            }
            try { cl.close(); } catch (IOException e) {}
        }
        realOut.flush();
    }

    static void emit(PrintStream o, int i, String st, double ms, String out, String err) {
        Base64.Encoder enc = Base64.getEncoder();
        o.println(i + "\t" + st + "\t" + ms + "\t" + enc.encodeToString(out.getBytes(StandardCharsets.UTF_8)) + "\t" + enc.encodeToString(err.getBytes(StandardCharsets.UTF_8)));
        o.flush();
    }
}
'''.replace("STACK_MB", str(STACK_MB) + "L")

ENTRY_STDIN = r'''public class Entry implements java.util.function.Function<String, String> {
    public String apply(String s) {
        try { Main.main(new String[0]); }
        catch (RuntimeException e) { throw e; }
        catch (Exception e) { throw new RuntimeException(e); }
        return null;
    }
}
'''

ENTRY_FUNC = r'''import java.util.*;
public class Entry implements java.util.function.Function<String, String> {
    @SuppressWarnings("unchecked")
    public String apply(String line) {
        List<Object> a = (List<Object>) J.parse(line);
        Solution s = new Solution();
        return Fmt.f(CALL);
    }
}
'''

# build/build.py의 JAVA_J와 같은 JSON 읽기 + long/문자열 지원
JAVA_J = r'''import java.util.*;
class J {
    static Object parse(String s) { int[] p = {0}; return val(s, p); }
    static void ws(String s, int[] p) { while (p[0] < s.length() && Character.isWhitespace(s.charAt(p[0]))) p[0]++; }
    static Object val(String s, int[] p) {
        ws(s, p);
        char c = s.charAt(p[0]);
        if (c == '[') {
            p[0]++; List<Object> l = new ArrayList<>(); ws(s, p);
            if (s.charAt(p[0]) == ']') { p[0]++; return l; }
            while (true) { l.add(val(s, p)); ws(s, p); char d = s.charAt(p[0]++); if (d == ']') break; }
            return l;
        }
        if (c == '"') {
            StringBuilder b = new StringBuilder(); p[0]++;
            while (s.charAt(p[0]) != '"') { char x = s.charAt(p[0]++); if (x == '\\') { char y = s.charAt(p[0]++); b.append(y == 'n' ? '\n' : y); } else b.append(x); }
            p[0]++; return b.toString();
        }
        if (s.startsWith("true", p[0])) { p[0] += 4; return Boolean.TRUE; }
        if (s.startsWith("false", p[0])) { p[0] += 5; return Boolean.FALSE; }
        int st = p[0];
        while (p[0] < s.length() && "-0123456789".indexOf(s.charAt(p[0])) >= 0) p[0]++;
        return Long.parseLong(s.substring(st, p[0]));
    }
    static int i(List<Object> a, int k) { return (int) (long) (Long) a.get(k); }
    static long l(List<Object> a, int k) { return (Long) a.get(k); }
    static String s(List<Object> a, int k) { return (String) a.get(k); }
    @SuppressWarnings("unchecked")
    static int[] ia(List<Object> a, int k) { List<Object> l = (List<Object>) a.get(k); int[] r = new int[l.size()]; for (int x = 0; x < r.length; x++) r[x] = (int) (long) (Long) l.get(x); return r; }
    @SuppressWarnings("unchecked")
    static long[] la(List<Object> a, int k) { List<Object> l = (List<Object>) a.get(k); long[] r = new long[l.size()]; for (int x = 0; x < r.length; x++) r[x] = (Long) l.get(x); return r; }
    @SuppressWarnings("unchecked")
    static int[][] iaa(List<Object> a, int k) { List<Object> l = (List<Object>) a.get(k); int[][] r = new int[l.size()][]; for (int x = 0; x < r.length; x++) r[x] = ia(l, x); return r; }
    @SuppressWarnings("unchecked")
    static String[] sa(List<Object> a, int k) { List<Object> l = (List<Object>) a.get(k); String[] r = new String[l.size()]; for (int x = 0; x < r.length; x++) r[x] = (String) l.get(x); return r; }
}
'''

# Python 채점기의 __fmt와 같은 모양으로 반환값을 글자로 바꾼다 (bool → true/false, 배열 → [1,2])
JAVA_FMT = r'''import java.util.*;
class Fmt {
    static String f(int x) { return Integer.toString(x); }
    static String f(long x) { return Long.toString(x); }
    static String f(boolean x) { return x ? "true" : "false"; }
    static String f(String x) { return x; }
    static String f(int[] x) { StringBuilder b = new StringBuilder("["); for (int i = 0; i < x.length; i++) { if (i > 0) b.append(','); b.append(x[i]); } return b.append(']').toString(); }
    static String f(long[] x) { StringBuilder b = new StringBuilder("["); for (int i = 0; i < x.length; i++) { if (i > 0) b.append(','); b.append(x[i]); } return b.append(']').toString(); }
    static String f(int[][] x) { StringBuilder b = new StringBuilder("["); for (int i = 0; i < x.length; i++) { if (i > 0) b.append(','); b.append(f(x[i])); } return b.append(']').toString(); }
    static String f(String[] x) { StringBuilder b = new StringBuilder("["); for (int i = 0; i < x.length; i++) { if (i > 0) b.append(','); b.append('"').append(x[i].replace("\\", "\\\\").replace("\"", "\\\"")).append('"'); } return b.append(']').toString(); }
    static String f(Object x) { return String.valueOf(x); }
}
'''


def available():
    return bool(JAVAC and JAVA)


def version():
    if not available():
        return None
    try:
        r = subprocess.run([JAVA, "-version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        line = [l for l in (r.stderr + r.stdout).splitlines() if "version" in l]
        return line[0].strip() if line else "java"
    except Exception:
        return None


def _clean(text):
    # JAVA_TOOL_OPTIONS 안내 줄과 임시 폴더 경로를 지워 지원자에게 보여 줄 메시지만 남긴다
    lines = [l for l in text.replace("\r", "").splitlines() if not l.startswith("Picked up ")]
    return re.sub(r"[^\s]*[\\/]\.java_cache[\\/][^\s]*?[\\/]", "", "\n".join(lines)).strip()


def _compile(dir_, files):
    r = subprocess.run([JAVAC, "-encoding", "UTF-8", "-nowarn", "-Xlint:none", "-d", str(dir_)] + [f.name for f in files],
                       cwd=dir_, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    return None if r.returncode == 0 else _clean(r.stderr + r.stdout)[:4000]


def _runner_dir():
    d = JCACHE / "runner"
    if not (d / "Runner.class").exists():
        d.mkdir(parents=True, exist_ok=True)
        (d / "Runner.java").write_text(RUNNER, encoding="utf-8")
        e = _compile(d, [d / "Runner.java"])
        if e:
            raise RuntimeError("Runner 컴파일 실패: " + e)
    return d


def _solution_dir(code, mode, call):
    key = hashlib.sha256((mode + "\0" + (call or "") + "\0" + code).encode()).hexdigest()[:20]
    d = JCACHE / "sol" / key
    ok = d / ".ok"
    if ok.exists():
        return d, None
    err_file = d / ".ce"
    if err_file.exists():
        return d, err_file.read_text(encoding="utf-8")
    d.mkdir(parents=True, exist_ok=True)
    if mode == "stdin":
        (d / "Main.java").write_text(code, encoding="utf-8")
        (d / "Entry.java").write_text(ENTRY_STDIN, encoding="utf-8")
        files = [d / "Main.java", d / "Entry.java"]
    else:
        (d / "Solution.java").write_text(code, encoding="utf-8")
        (d / "Entry.java").write_text(ENTRY_FUNC.replace("CALL", call), encoding="utf-8")
        (d / "J.java").write_text(JAVA_J, encoding="utf-8")
        (d / "Fmt.java").write_text(JAVA_FMT, encoding="utf-8")
        files = [d / "Solution.java", d / "Entry.java", d / "J.java", d / "Fmt.java"]
    e = _compile(d, files)
    if e:
        # 지원자 실수로 난 오류인지 실행기 문제인지 메시지로 구분할 수 있게 원문을 남긴다
        err_file.write_text(e, encoding="utf-8")
        return d, e
    ok.write_text("", encoding="utf-8")
    return d, None


def run(code, mode, call, cases, limit_ms, on_each=None):
    """cases: 입력 문자열 목록 (func 모드는 인자 JSON 배열 문자열). 반환: {'ce': 메시지} 또는 {'results': [...]}"""
    if not available():
        return {"ce": "이 PC에서 javac/java를 찾지 못했습니다. JDK 17 이상을 설치하고 PATH에 넣은 뒤 서버를 다시 켜세요."}
    if mode == "func" and not call:
        return {"ce": "이 문제는 Java 호출 정보(java_call)가 없어 Java로 채점할 수 없습니다."}
    rd = _runner_dir()
    sd, ce = _solution_dir(code, mode, call)
    if ce:
        return {"ce": ce}
    work = CACHE / "work"
    work.mkdir(parents=True, exist_ok=True)
    cf = work / (hashlib.sha256(os.urandom(8)).hexdigest()[:12] + ".txt")
    cf.write_text("\n".join(base64.b64encode(c.encode()).decode() for c in cases) + "\n", encoding="utf-8")
    results = [None] * len(cases)

    def put(k, r):
        results[k] = r
        if on_each:
            on_each(k, r)
    i = 0
    try:
        while i < len(cases):
            budget = (limit_ms + 2000) * (len(cases) - i) / 1000 + 15
            state = {"hung": False}   # 이번 JVM이 HANG/EXIT로 스스로 끝났는지

            def on_line(line):
                parts = line.split("\t")
                if len(parts) != 5 or not parts[0].isdigit():
                    return
                k, st, ms = int(parts[0]), parts[1], float(parts[2])
                out = base64.b64decode(parts[3]).decode("utf-8", "replace")
                err = _clean(base64.b64decode(parts[4]).decode("utf-8", "replace"))
                if st == "HANG":
                    state["hung"] = True
                    put(k, {"out": "", "err": None, "ms": limit_ms + 2000, "hang": True})
                elif st == "EXIT":
                    state["hung"] = True  # JVM이 이 케이스에서 끝났다. 다음 케이스는 새 JVM으로 이어 간다
                    put(k, {"out": out, "err": None, "ms": ms})
                else:
                    put(k, {"out": out, "err": (err or "예외가 발생했습니다") if st == "RE" else None, "ms": ms})
            stdout, rc, stderr = stream_run([JAVA, "-Xmx1g", "-XX:+UseSerialGC", "-cp", str(rd), "Runner", str(sd), str(cf), str(i), str(limit_ms)], budget, on_line)
            hung = state["hung"]
            while i < len(cases) and results[i] is not None:
                i += 1
            if i < len(cases) and not hung:
                # 이 케이스에서 JVM이 결과 없이 끝났다: System.exit 호출, 메모리 초과, 시간 초과로 강제 종료 등
                msg = _clean(stderr)[-1500:]
                if rc == -9:
                    put(i, {"out": "", "err": None, "ms": limit_ms + 2000, "hang": True})
                elif "OutOfMemoryError" in msg:
                    put(i, {"out": "", "err": "메모리 초과 (OutOfMemoryError)", "ms": 0})
                else:
                    put(i, {"out": "", "err": "실행이 비정상 종료되었습니다 (종료 코드 " + str(rc) + ").\n" + msg, "ms": 0})
                i += 1
    finally:
        try:
            cf.unlink()
        except OSError:
            pass
    return {"results": results}

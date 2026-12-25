package com.phmagnet;

import android.webkit.ValueCallback;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.Window;
import android.webkit.ConsoleMessage;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.zip.GZIPInputStream;

public class MainActivity extends Activity {

    private WebView web;
    private final ExecutorService pool = Executors.newFixedThreadPool(4);
    private static final String UA =
            "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) " +
            "Chrome/131.0.0.0 Mobile Safari/537.36";

    /* 远端 UI（热更新）：电脑端 source_hub 用 /ui/ 把 assets 里的前端原样吐出来，
       启动时先探一眼 /ui.json，能拿到就用电脑上的页面，拿不到就用内置资源。
       这样一来改界面只要改电脑上的文件、手机重开 App，不必为了一个按钮重装 APK。 */
    private static final String ASSET_URL = "file:///android_asset/index.html";
    private static final String PREF = "nf";
    private static final String K_HUB = "hub";
    private volatile boolean fellBack = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().setStatusBarColor(Color.parseColor("#0b0b10"));
        getWindow().setNavigationBarColor(Color.parseColor("#0b0b10"));

        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0b0b10"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setSupportZoom(false);
        s.setTextZoom(100);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            s.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);
        }
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                String sch = u.getScheme() == null ? "" : u.getScheme();
                // 磁力等外部协议交给系统处理，页面内只保留 http(s)
                if (!"http".equals(sch) && !"https".equals(sch) && !"file".equals(sch)) {
                    openExternal(u.toString());
                    return true;
                }
                return false;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                /* 远端 UI 打不开（电脑关机、隧道断了）→ 立刻退回内置页面，绝不能白屏 */
                if (r != null && r.isForMainFrame() && !fellBack) {
                    String cur = v.getUrl() == null ? "" : v.getUrl();
                    if (!cur.startsWith("file:")) {
                        fellBack = true;
                        v.loadUrl(ASSET_URL);
                    }
                }
            }
        });
        web.addJavascriptInterface(new Bridge(), "Android");
        /* 不设 WebChromeClient 的话 console 全丢，出问题时无从查起。
           这里只做透传，不弹原生对话框（页面自己做，prompt 在没设 chrome client 时不弹，
           所以前端已经改成内嵌输入行，不依赖它） */
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(ConsoleMessage m) {
                /* ConsoleMessage 只有 message/messageLevel/lineNumber/sourceId，
                   没有 columnNumber()，写上去直接编译不过 */
                android.util.Log.d("NFWEB", m.message() + " @" + m.lineNumber());
                return true;
            }
        });
        setContentView(web);
        boot();
    }

    /* ---------------- 远端 UI（热更新） ---------------- */

    private String hub() {
        SharedPreferences sp = getSharedPreferences(PREF, MODE_PRIVATE);
        return sp.getString(K_HUB, "");
    }

    /** 归一：允许用户填 IP:端口、贴 /codes.json 全路径、带 ?t=token */
    private static String normalizeHub(String h) {
        String s = h == null ? "" : h.trim();
        if (s.isEmpty()) return "";
        if (!s.startsWith("http://") && !s.startsWith("https://")) s = "http://" + s;
        s = s.replaceAll("(?i)/codes\\.json$", "");
        s = s.replaceAll("[?#].*$", "");
        return s.replaceAll("/+$", "");
    }

    /** 启动路由：电脑在 → 用电脑上的页面；不在 → 内置资源。800ms 探不到就当不在 */
    private void boot() {
        seedBuiltinData();          /* 先播种，页面一加载就能读到磁力 */
        final String base = normalizeHub(hub());
        if (base.isEmpty()) {
            web.loadUrl(ASSET_URL);
            return;
        }
        pool.execute(new Runnable() {
            @Override
            public void run() {
                int ver = 0;
                try {
                    JSONObject j = new JSONObject(httpGet(base + "/ui.json", 800));
                    if (j.optBoolean("ok", false)) ver = j.optInt("ver", 0);
                } catch (Exception e) {
                    ver = 0;
                }
                final String url = ver > 0 ? (base + "/ui/?v=" + ver) : ASSET_URL;
                android.util.Log.d("NFWEB", "boot → " + url);
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() { web.loadUrl(url); }
                });
            }
        });
    }

    /* ---------------- 脱机包的文件辅助 ---------------- */

    /** 把 APK 里带的磁力包播种到 App 私有目录。
     *
     *  为什么要这一层：v2.7 起走「不依赖电脑」的路子 —— 磁力库不再靠连电脑同步，
     *  而是随包发行。assets 里存的是 gz（8.6MB → 3.9MB），首启解压到 files/off/mags。
     *
     *  标记文件里存的是「包签名」（assets 里 gz 的未压缩字节数），不是空文件。
     *  教训：v2.7.0 用空文件当标记，于是老用户升到 v2.7.1（磁力从 4 万涨到 6 万）
     *  时标记还在，新包直接被跳过，手机上永远是旧数据。改签名判断后，包一换就重播种。
     *  覆盖前把旧文件留一份 .bak，用户手动同步过的数据不至于丢。
     */
    private void seedBuiltinData() {
        seedBuiltinData(false);
    }

    /** force=true 时忽略签名，直接从内置包重铺一次。
     *  用途：「同步磁力」那个按钮在纯离线时连不上电脑，但数据其实早就随包在手机里了，
     *  用户想"再存一遍"应该就地重铺，而不是被提示去连电脑。 */
    private long seedBuiltinData(boolean force) {
        long mags = seedOnePackage("seed_mags.json.gz", "mags", force);
        long ed2k = seedOnePackage("seed_ed2k.json.gz", "ed2k", force);
        android.util.Log.d("NFWEB", "播种结果：mags=" + mags + " ed2k=" + ed2k);
        return mags;
    }

    /** 通用播种：assets 里的 gz 解压到 files/off/<name>，用「gz 未压缩字节数」当签名。
     *
     *  签名为什么不用空标记文件：v2.7.0 就是这么干的，结果老用户升到 v2.7.1
     *  （磁力从 4 万涨到 6 万）时标记还在，新包直接被跳过，手机上永远是旧数据。
     *  覆盖前留一份 .bak，用户手动同步过的数据不至于丢。
     */
    private long seedOnePackage(String asset, String name, boolean force) {
        File mark = offFile(name + ".seeded");
        File dst = offFile(name);
        long sig = 0;
        try {
            android.content.res.AssetFileDescriptor fd = getAssets().openFd(asset);
            sig = fd.getLength();          /* 未压缩长度，包一改就变 */
            fd.close();
        } catch (Exception e) {
            android.util.Log.d("NFWEB", asset + " 不在包里，跳过");
            return 0;
        }
        String cur = String.valueOf(sig);
        if (!force && dst.exists() && mark.exists()) {
            try {
                String old = new String(readAll(new java.io.FileInputStream(mark)), "UTF-8").trim();
                if (cur.equals(old)) return dst.length();
            } catch (Exception ignored) {
                /* 标记读不出来就当没播种过 */
            }
        }
        try {
            InputStream in = new GZIPInputStream(getAssets().open(asset));
            byte[] raw = readAll(in);
            if (raw.length < 512) return 0;
            if (dst.exists() && force) {
                File bak = offFile(name + ".bak");
                writeAtomic(new File(bak.getPath() + ".tmp"), bak,
                            readAll(new java.io.FileInputStream(dst)));
            }
            writeAtomic(new File(dst.getPath() + ".tmp"), dst, raw);
            writeAtomic(new File(mark.getPath() + ".tmp"), mark, cur.getBytes("UTF-8"));
            android.util.Log.d("NFWEB", "播种 " + name + " " + raw.length + " 字节 sig=" + sig);
            return raw.length;
        } catch (Exception e) {
            android.util.Log.d("NFWEB", "播种 " + name + " 失败：" + e);
            return 0;
        }
    }

    private File offDir() {
        File d = new File(getFilesDir(), "off");
        if (!d.exists()) d.mkdirs();
        return d;
    }

    private File covDir() {
        File d = new File(getFilesDir(), "cov");
        if (!d.exists()) d.mkdirs();
        return d;
    }

    private File offFile(String name) {
        return new File(offDir(), name);
    }

    /** 同一张封面可能以 .jpg/.webp/.png 之一存着，探测全部 */
    private File covFile(String key) {
        for (String ext : new String[]{".jpg", ".webp", ".png", ".gif"}) {
            File f = new File(covDir(), key + ext);
            if (f.exists() && f.length() > 0) return f;
        }
        return null;
    }

    private static String md5(String s) {
        try {
            MessageDigest m = MessageDigest.getInstance("MD5");
            byte[] b = m.digest(s.getBytes("UTF-8"));
            StringBuilder sb = new StringBuilder(b.length * 2);
            for (byte x : b) sb.append(String.format("%02x", x));
            return sb.toString();
        } catch (Exception e) {
            return "x" + Integer.toHexString(s.hashCode());
        }
    }

    /** 先写 .tmp 再改名：手机上被杀的进程很多，直接覆盖会留下半个文件 */
    private static boolean writeAtomic(File tmp, File dst, byte[] data) {
        FileOutputStream os = null;
        try {
            os = new FileOutputStream(tmp);
            os.write(data);
            os.getFD().sync();
            os.close();
            os = null;
            if (dst.exists() && !dst.delete()) return false;
            return tmp.renameTo(dst);
        } catch (Exception e) {
            return false;
        } finally {
            if (os != null) try { os.close(); } catch (Exception ignored) { }
        }
    }

    private static byte[] readAll(InputStream in) throws Exception {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        int n;
        while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
        in.close();
        return bos.toByteArray();
    }

    private static byte[] readAll(FileInputStream in) throws Exception {
        return readAll((InputStream) in);
    }

    /** 取一张图：成功（200 且 Content-Type 是 image/*）返回字节，否则 null。
     *  ctOut[0] 回传真正的 Content-Type，调用方据此决定落盘扩展名。 */
    private byte[] fetchImage(String u, int connectMs, int readMs, String[] ctOut) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(u).openConnection();
            c.setConnectTimeout(connectMs);
            c.setReadTimeout(readMs);
            c.setInstanceFollowRedirects(true);
            c.setRequestProperty("User-Agent", UA);
            c.setRequestProperty("Accept", "image/avif,image/webp,image/*,*/*;q=0.8");
            int code = c.getResponseCode();
            if (code != 200) return null;
            String ct = String.valueOf(c.getContentType());
            if (!ct.startsWith("image/")) return null;
            byte[] b = readAll(c.getInputStream());
            if (b == null || b.length == 0) return null;
            ctOut[0] = ct;
            return b;
        } catch (Exception e) {
            return null;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    /** 封面 → data URI。
     *
     *  历史：以前 url 传的一定是 hub 的 /cover 代理地址，理由写在注释里「手机直连不了
     *  dmm 图床」。实测下来 up-timely / fc2 / jdbstatic 这些手机都能直连，只有 dmm 那批
     *  不行；而且纯离线模式下根本没有电脑，代理地址拼不出来 —— 结果就是「缓存封面」这个
     *  按钮在没连电脑时一张也下不了。
     *
     *  现在改成：缓存 key 用「原图地址」的 md5，先直连，直连拿不到再退到电脑 /cover 代理。
     *  电脑关着也能把封面存进手机，电脑开着时 dmm 那批照样能下。
     */
    private String coverDataUri(String url) throws Exception {
        if (url == null || url.isEmpty()) return "";
        if (!url.startsWith("http://") && !url.startsWith("https://")) return "";
        String key = md5(url);
        byte[] data;
        String ext;
        File f = covFile(key);
        if (f != null) {
            String nm = f.getName();
            ext = nm.substring(nm.lastIndexOf('.'));
            data = readAll(new FileInputStream(f));
        } else {
            String[] ctBox = new String[1];
            byte[] raw = fetchImage(url, 6000, 14000, ctBox);        /* 1) 直连图床 */
            if (raw == null) {
                String b = normalizeHub(hub());
                if (!b.isEmpty()) {                                   /* 2) 退到电脑代理 */
                    raw = fetchImage(b + "/cover?u="
                                     + java.net.URLEncoder.encode(url, "UTF-8"),
                                     8000, 22000, ctBox);
                }
            }
            if (raw == null || raw.length == 0) return "";
            String ct = ctBox[0] == null ? "" : ctBox[0];
            ext = ct.contains("webp") ? ".webp" : (ct.contains("png") ? ".png" : ".jpg");
            File dst = new File(covDir(), key + ext);
            writeAtomic(new File(dst.getPath() + ".tmp"), dst, raw);
            data = raw;
        }
        if (data.length == 0) return "";
        String mime = ".webp".equals(ext) ? "image/webp"
                : (".png".equals(ext) ? "image/png"
                : (".gif".equals(ext) ? "image/gif" : "image/jpeg"));
        return "data:" + mime + ";base64,"
                + android.util.Base64.encodeToString(data, android.util.Base64.NO_WRAP);
    }

    /** 异步网络桥：JS 调 Android.get(url, id)，结果回到 window.__netGet(id, ok, body) */
    private class Bridge {
        @JavascriptInterface
        public void get(final String url, final String reqId) {
            pool.execute(new Runnable() {
                @Override
                public void run() {
                    String body;
                    boolean ok = true;
                    try {
                        body = httpGet(url);
                    } catch (Exception e) {
                        ok = false;
                        body = friendly(e);
                    }
                    final String js = "window.__netGet(" + JSONObject.quote(reqId) + "," +
                            (ok ? "true" : "false") + "," + JSONObject.quote(body) + ")";
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() { web.evaluateJavascript(js, null); }
                    });
                }
            });
        }

        @JavascriptInterface
        public void post(final String url, final String payload, final String reqId) {
            pool.execute(new Runnable() {
                @Override
                public void run() {
                    String body;
                    boolean ok = true;
                    try {
                        body = httpPost(url, payload);
                    } catch (Exception e) {
                        ok = false;
                        body = friendly(e);
                    }
                    final String js = "window.__netGet(" + JSONObject.quote(reqId) + "," +
                            (ok ? "true" : "false") + "," + JSONObject.quote(body) + ")";
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() { web.evaluateJavascript(js, null); }
                    });
                }
            });
        }

        /** 页面把「电脑地址」同步给 Java，下次启动才知道去哪个地址取热更新 UI */
        @JavascriptInterface
        public void setHub(final String url) {
            String b = normalizeHub(url);
            if (b.isEmpty()) return;
            getSharedPreferences(PREF, MODE_PRIVATE).edit().putString(K_HUB, b).apply();
        }

        @JavascriptInterface
        public void copy(final String text) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                    if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("magnet", text));
                }
            });
        }

        @JavascriptInterface
        public String readClip() {
            try {
                ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm == null || !cm.hasPrimaryClip()) return "";
                ClipData clip = cm.getPrimaryClip();
                if (clip == null || clip.getItemCount() == 0) return "";
                CharSequence cs = clip.getItemAt(0).coerceToText(MainActivity.this);
                return cs == null ? "" : cs.toString();
            } catch (Exception e) {
                return "";
            }
        }

        @JavascriptInterface
        public void openMagnet(final String url) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() { openExternal(url); }
            });
        }

        @JavascriptInterface
        public void toast(final String msg) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() { Toast.makeText(MainActivity.this, msg, Toast.LENGTH_SHORT).show(); }
            });
        }

        /** 兜底：有些机型 WebView 加载大的 file:// 资源会静默失败，
         *  这时由 Java 直接把 offline.js 读出来 evaluateJavascript 执行一遍。 */
        @JavascriptInterface
        public String loadOffline() {
            try {
                InputStream in = getAssets().open("offline.js");
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
                in.close();
                final String code = bos.toString("UTF-8");
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        try {
                            web.evaluateJavascript(code, null);
                        } catch (Exception ignored) { }
                    }
                });
                return "ok:" + code.length();
            } catch (final Exception e) {
                return "err:" + (e.getMessage() == null ? e.toString() : e.getMessage());
            }
        }

        /** 个人信息库落盘备份。
         *  file:// 源下的 localStorage 在部分厂商 WebView 上会被清（重启即丢），
         *  光靠它存收藏等于把数据放在沙子上。JS 每次写完都同步存一份到这里，
         *  启动时若 localStorage 读不到再回灌，等于只多一份几十 KB 的冗余。 */
        @JavascriptInterface
        public String saveStore(final String json) {
            if (json == null || json.length() < 2) return "err:empty";
            File tmp = new File(getFilesDir(), "store.json.tmp");
            File dst = new File(getFilesDir(), "store.json");
            FileOutputStream os = null;
            try {
                os = new FileOutputStream(tmp);
                os.write(json.getBytes("UTF-8"));
                os.getFD().sync();
                os.close();
                os = null;
                if (dst.exists() && !dst.delete()) return "err:del";
                if (!tmp.renameTo(dst)) return "err:rename";
                return "ok:" + json.length();
            } catch (Exception e) {
                return "err:" + (e.getMessage() == null ? e.toString() : e.getMessage());
            } finally {
                if (os != null) try { os.close(); } catch (Exception ignored) { }
            }
        }

        @JavascriptInterface
        public String loadStore() {
            try {
                File f = new File(getFilesDir(), "store.json");
                if (!f.exists() || f.length() == 0) return "";
                FileInputStream in = new FileInputStream(f);
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
                in.close();
                return bos.toString("UTF-8");
            } catch (Exception e) {
                return "";
            }
        }

        /* ---------------- 脱机包：番号/磁力 + 封面 ----------------
         * 为什么不放 WebView 的 localStorage / IndexedDB：
         *   热更新时页面来自 http://ip:8899，电脑关机回退 file:///android_asset，
         *   这是两个不同的 origin，存储完全隔离。真要做到"关机也拿得到"，
         *   数据必须落在 origin 之外 —— 也就是这里，App 私有目录。
         */

        @JavascriptInterface
        public String offPut(final String name, final String json) {
            if (name == null || name.isEmpty() || json == null) return "err:empty";
            try {
                File f = offFile(name);
                byte[] data = json.getBytes("UTF-8");
                boolean ok = writeAtomic(new File(f.getPath() + ".tmp"), f, data);
                return ok ? ("ok:" + data.length) : "err:write";
            } catch (Exception e) {
                return "err:" + friendly(e);
            }
        }

        @JavascriptInterface
        public String offGet(final String name) {
            if (name == null || name.isEmpty()) return "";
            File f = offFile(name);
            if (!f.exists() || f.length() == 0) return "";
            try {
                return new String(readAll(new FileInputStream(f)), "UTF-8");
            } catch (Exception e) {
                return "";
            }
        }

        /** "字节数,时间戳" —— 前端据此显示"脱机库有多少、什么时候同步的" */
        @JavascriptInterface
        public String offStat(final String name) {
            File f = offFile(name == null ? "" : name);
            if (!f.exists()) return "0,0";
            return f.length() + "," + (f.lastModified() / 1000L);
        }

        @JavascriptInterface
        public String offDel(final String name) {
            File f = offFile(name == null ? "" : name);
            return (f.exists() && f.delete()) ? "ok" : "err";
        }

        /** 从 APK 内置包就地重铺磁力库。纯离线也能用，不需要电脑。
         *  返回 "ok:<解压后字节数>"。同步执行，前端点按钮时给个"正在重铺"提示即可。 */
        @JavascriptInterface
        public String seedNow() {
            try {
                long n = seedBuiltinData(true);
                return n > 0 ? ("ok:" + n) : "err:内置包不可用";
            } catch (Exception e) {
                return "err:" + friendly(e);
            }
        }

        /** 单张封面：磁盘有就直接给，没有就下（url 已由前端拼成 hub 的 /cover 代理） */
        @JavascriptInterface
        public void covGet(final String url, final String reqId) {
            pool.execute(new Runnable() {
                @Override
                public void run() {
                    String data = "";
                    try {
                        data = coverDataUri(url);
                    } catch (Exception ignored) { }
                    final String js = "window.__covRes(" + JSONObject.quote(reqId == null ? "" : reqId)
                            + "," + (data.isEmpty() ? "false" : "true") + ","
                            + JSONObject.quote(data) + ")";
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            try { web.evaluateJavascript(js, null); } catch (Exception ignored) { }
                        }
                    });
                }
            });
        }

        /** 批量缓存封面：listJson 是 JSON 数组，元素是 hub 的 /cover 完整地址 */
        @JavascriptInterface
        public void covSync(final String listJson, final String reqId) {
            final String id = reqId == null ? "" : reqId;
            pool.execute(new Runnable() {
                @Override
                public void run() {
                    int total = 0, ok = 0, fail = 0;
                    try {
                        JSONArray a = new JSONArray(listJson == null ? "[]" : listJson);
                        total = a.length();
                        for (int i = 0; i < a.length(); i++) {
                            try {
                                if (coverDataUri(a.getString(i)).isEmpty()) fail++;
                                else ok++;
                            } catch (Exception e) {
                                fail++;
                            }
                            if (i % 5 == 4 || i == a.length() - 1) {
                                final int p = i + 1, o = ok, fl = fail, t = total;
                                runOnUiThread(new Runnable() {
                                    @Override
                                    public void run() {
                                        try {
                                            web.evaluateJavascript("window.__covProg("
                                                    + JSONObject.quote(id) + "," + p + "," + t + ","
                                                    + o + "," + fl + ")", null);
                                        } catch (Exception ignored) { }
                                    }
                                });
                            }
                        }
                    } catch (Exception e) {
                        total = 0;
                    }
                    final int o2 = ok, f2 = fail, t2 = total;
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            try {
                                web.evaluateJavascript("window.__covDone("
                                        + JSONObject.quote(id) + "," + o2 + "," + t2 + ","
                                        + f2 + ")", null);
                            } catch (Exception ignored) { }
                        }
                    });
                }
            });
        }

        /** "张数,总字节" */
        @JavascriptInterface
        public String covStat() {
            File d = new File(getFilesDir(), "cov");
            File[] fs = d.listFiles();
            int n = 0;
            long b = 0;
            if (fs != null) {
                for (File f : fs) {
                    String nm = f.getName();
                    if (nm.endsWith(".tmp") || nm.endsWith(".part")) continue;
                    n++;
                    b += f.length();
                }
            }
            return n + "," + b;
        }

        @JavascriptInterface
        public String covClear() {
            File d = new File(getFilesDir(), "cov");
            File[] fs = d.listFiles();
            int n = 0;
            if (fs != null) {
                for (File f : fs) {
                    if (f.delete()) n++;
                }
            }
            return "ok:" + n;
        }

        @JavascriptInterface
        public String diag() {
            try {
                InputStream in = getAssets().open("offline.js");
                int n = in.available();
                in.close();
                return "asset:" + n + ",sdk:" + Build.VERSION.SDK_INT;
            } catch (Exception e) {
                return "noasset:" + e;
            }
        }
    }

    private void openExternal(String url) {
        String u = url == null ? "" : url.trim();
        boolean ed = u.startsWith("ed2k://");
        try {
            Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse(u));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (Exception e) {
            /* ed2k 只有迅雷 / 电驴这类客户端能接；没装就只剩复制这条路 */
            Toast.makeText(this, ed ? "没有应用能接 ed2k，先复制再粘到迅雷里"
                                    : "没有能打开磁力链接的应用", Toast.LENGTH_LONG).show();
        }
    }

    private String httpPost(String urlStr, String payload) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(urlStr).openConnection();
        try {
            c.setConnectTimeout(8000);
            c.setReadTimeout(24000);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("User-Agent", UA);
            c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            c.setRequestProperty("Accept", "application/json");
            byte[] data = payload.getBytes("UTF-8");
            c.setFixedLengthStreamingMode(data.length);
            OutputStream os = c.getOutputStream();
            os.write(data);
            os.close();
            int code = c.getResponseCode();
            InputStream in = code >= 400 ? c.getErrorStream() : c.getInputStream();
            if (in == null) throw new Exception("HTTP " + code);
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
            in.close();
            String text = bos.toString("UTF-8");
            if (code >= 400) throw new Exception("HTTP " + code + "，服务端拒绝了这次写入");
            return text;
        } finally {
            c.disconnect();
        }
    }

    private String httpGet(String urlStr) throws Exception {
        return httpGet(urlStr, 8000, 20000);
    }

    /** 短超时版：启动探 /ui.json 用 800ms，不能按 8s 干等，否则开 App 要卡一轮 */
    private String httpGet(String urlStr, int timeoutMs) throws Exception {
        return httpGet(urlStr, timeoutMs, timeoutMs);
    }

    private String httpGet(String urlStr, int connectMs, int readMs) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(urlStr).openConnection();
        try {
            /* 超时上限 8+20=28s。JS 侧 netGet 兜底 35s，必须比这里大：
               反过来会出现"界面报超时失败、请求其实成功了"的假故障 */
            c.setConnectTimeout(connectMs);
            c.setReadTimeout(readMs);
            c.setInstanceFollowRedirects(true);
            c.setRequestProperty("User-Agent", UA);
            c.setRequestProperty("Accept", "text/html,application/xhtml+xml,*/*;q=0.8");
            c.setRequestProperty("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.6");
            c.setRequestProperty("Accept-Encoding", "gzip");
            int code = c.getResponseCode();
            InputStream in = code >= 400 ? c.getErrorStream() : c.getInputStream();
            if (in == null) throw new Exception("HTTP " + code);
            String enc = c.getContentEncoding();
            if (enc != null && enc.toLowerCase().contains("gzip")) in = new GZIPInputStream(in);
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
            in.close();
            String text = bos.toString("UTF-8");
            if (code >= 400) throw new Exception("HTTP " + code + "，站点可能拦截了请求");
            return text;
        } finally {
            c.disconnect();
        }
    }

    private String friendly(Exception e) {
        String m = e.getMessage() == null ? e.toString() : e.getMessage();
        if (m.contains("Unable to resolve host") || m.contains("UnknownHost")) {
            return "域名解析失败：代理没开，或网络断开了";
        }
        if (m.contains("timeout") || m.contains("timed out")) {
            return "请求超时：代理不通或节点太慢";
        }
        return m;
    }

    /* 单页 WebView：浏览器历史永远是空的，canGoBack() 恒为 false。
       系统侧滑返回 / 返回键会走到这里，旧代码直接 super 退出 APP，
       导致磁力详情浮层、侧边抽屉这些"页面内的层"根本没机会关闭。
       改成先问页面：window.__nfBack() 返回 true 表示页面自己关掉了一层，
       返回 false 才是真的没有层可退、允许退出。 */
    @Override
    public void onBackPressed() {
        if (web == null) { super.onBackPressed(); return; }
        try {
            web.evaluateJavascript(
                "(function(){try{return window.__nfBack&&window.__nfBack()?1:0}catch(e){return 0}})()",
                new ValueCallback<String>() {
                    @Override
                    public void onReceiveValue(String value) {
                        if (!"1".equals(value)) {
                            MainActivity.super.onBackPressed();
                        }
                    }
                });
        } catch (Exception e) {
            super.onBackPressed();
        }
    }
}

#!/usr/bin/env python3
"""pomnote の Android アプリ（APK）のプロジェクト一式を、この1ファイルから書き出す。
GitHub Actions が実行して APK を作る。

中身は「https://aji-daze.github.io/pomnote/ を開くだけの、枠のないブラウザ（WebView）」。
アプリ本体（書く画面・辞書・同期など）は Web 側にあり、Web 側を更新すれば APK も新しくなる。

セキュリティの方針
- 開くのは pomnote のページだけ。ほかのリンクは外のブラウザに渡す（intent: など危ない形式は開かない）
- ページからアプリを呼べる口は「選んだフォルダの読み書き」（PomnoteNative）だけ。pomnote のページを表示しているときしか動かない
- 端末のファイルを WebView から直接読ませない（ファイルは「ファイルを選ぶ」画面で選んだものだけ）
- 暗号化されていない通信（http）は使わない。デバッグ接続は切る。自動バックアップは使わない
- 求める権限はインターネットだけ
"""
import os
import urllib.request

ROOT = os.getcwd()
PKG = "app.pomnote"
PKG_DIR = "app/src/main/java/app/pomnote"
RES = "app/src/main/res"
SITE = "https://aji-daze.github.io/pomnote/"


def w(path, content):
    full = os.path.join(ROOT, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)


# ---------------------------------------------------------------- gradle
w("settings.gradle", r"""pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = "pomnote"
include ':app'
""")

w("build.gradle", r"""plugins {
    id 'com.android.application' version '8.7.3' apply false
}
""")

w("gradle.properties", r"""org.gradle.jvmargs=-Xmx3g -Dfile.encoding=UTF-8
""")

w("app/build.gradle", r"""plugins {
    id 'com.android.application'
}

android {
    namespace 'app.pomnote'
    compileSdk 35

    defaultConfig {
        applicationId 'app.pomnote'
        minSdk 24
        // 35 にすると Android 15 で画面の端まで描く表示が強制され、上部がカメラの穴に重なるので 34 にしておく
        targetSdk 34
        versionCode Integer.parseInt(System.getenv('VERSION_CODE') ?: '1')
        versionName '1.0.' + (System.getenv('VERSION_CODE') ?: '1')
    }

    // 署名鍵とパスワードは GitHub Secrets から渡す（リポジトリには置かない）
    signingConfigs {
        release {
            storeFile file('../signing.p12')
            storeType 'pkcs12'
            storePassword System.getenv('SIGNING_PASSWORD')
            keyAlias 'pomnote'
            keyPassword System.getenv('SIGNING_PASSWORD')
        }
    }

    buildTypes {
        release {
            signingConfig signingConfigs.release
            minifyEnabled false
        }
    }

    compileOptions {
        sourceCompatibility JavaVersion.VERSION_17
        targetCompatibility JavaVersion.VERSION_17
    }

    lint {
        abortOnError false
        checkReleaseBuilds false
    }
}

tasks.withType(JavaCompile) {
    options.encoding = 'UTF-8'
}
""")

# ---------------------------------------------------------------- manifest
w("app/src/main/AndroidManifest.xml", r"""<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">

    <uses-permission android:name="android.permission.INTERNET" />

    <application
        android:label="pomnote"
        android:icon="@mipmap/ic_launcher"
        android:roundIcon="@mipmap/ic_launcher"
        android:theme="@style/AppTheme"
        android:allowBackup="false"
        android:fullBackupContent="false"
        android:dataExtractionRules="@xml/no_backup"
        android:usesCleartextTraffic="false">

        <activity
            android:name=".MainActivity"
            android:exported="true"
            android:launchMode="singleTask"
            android:windowSoftInputMode="adjustResize"
            android:configChanges="orientation|screenSize|smallestScreenSize|screenLayout|keyboard|keyboardHidden|navigation|uiMode">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
""")

# Android 12 以降の自動バックアップ・機種変更時の引き継ぎから、アプリの中身を外す（原稿は同期で引き継ぐ）
w(f"{RES}/xml/no_backup.xml", r"""<?xml version="1.0" encoding="utf-8"?>
<data-extraction-rules>
    <cloud-backup>
        <exclude domain="root" />
        <exclude domain="file" />
        <exclude domain="database" />
        <exclude domain="sharedpref" />
        <exclude domain="external" />
    </cloud-backup>
    <device-transfer>
        <exclude domain="root" />
        <exclude domain="file" />
        <exclude domain="database" />
        <exclude domain="sharedpref" />
        <exclude domain="external" />
    </device-transfer>
</data-extraction-rules>
""")

# ---------------------------------------------------------------- java
w(f"{PKG_DIR}/MainActivity.java", r"""package app.pomnote;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.Window;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONObject;

public class MainActivity extends Activity {
    static final String HOST = "aji-daze.github.io";
    static final String PATH = "/pomnote/";
    static final String BASE = "https://" + HOST + PATH;
    static final int PICK_FILE = 1;
    static final int PICK_FOLDER = 2;

    // 戻るボタン: パネル・辞書・読書・ダイアログが開いていれば閉じる。何も開いていなければ true 以外を返す
    static final String BACK_JS = "(function(){"
        + "var d=document.querySelector('dialog[open]');"
        + "if(d){var b=[].slice.call(d.querySelectorAll('button')).filter(function(x){return /閉じる|キャンセル/.test(x.textContent);})[0];"
        + "if(b){b.click();}else{d.close();}return true;}"
        + "if(document.querySelector('#panel:not([hidden]),#bookView:not([hidden]),#dictView:not([hidden]),#readBar:not([hidden])')){"
        + "document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));return true;}"
        + "return false;})()";

    static final String OFFLINE_HTML = "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
        + "<body style='margin:0;padding:48px 24px;background:#fbf9f3;color:#23211c;font-family:serif;line-height:1.8'>"
        + "<h2 style='font-weight:600'>pomnote を開けませんでした</h2>"
        + "<p>初めて開くときだけ、インターネットへの接続が必要です。Wi-Fi などにつないでから、もう一度読み込んでください。<br>"
        + "一度開けば、次からはネットがなくても使えます。</p>"
        + "<p><a href='" + BASE + "' style='display:inline-block;padding:12px 20px;border-radius:8px;background:#b5452b;color:#fff;text-decoration:none'>もう一度読み込む</a></p>";

    private WebView web;
    private ValueCallback<Uri[]> fileCallback;
    private volatile boolean ownPage = false;   // いま pomnote のページを表示しているか（窓口はそのときだけ動く）
    private int pickId = 0;
    private Folder folder;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Window win = getWindow();
        win.setStatusBarColor(Color.parseColor("#FBF9F3"));
        if (Build.VERSION.SDK_INT >= 23) {
            win.getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        }

        WebView.setWebContentsDebuggingEnabled(false);
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);   // 原稿は IndexedDB に保存される
        s.setDatabaseEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setSupportMultipleWindows(false);
        s.setJavaScriptCanOpenWindowsAutomatically(false);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setTextZoom(100);
        if (Build.VERSION.SDK_INT >= 26) s.setSafeBrowsingEnabled(true);

        folder = new Folder(this);
        web.addJavascriptInterface(new Bridge(), "PomnoteNative");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView v, String url, android.graphics.Bitmap icon) {
                ownPage = url != null && isOwn(Uri.parse(url));
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (isOwn(u) || isSignIn(u)) return false;
                openOutside(u);
                return true;
            }

            // 初めて開くときにネットがないと、ページを保存できていないので開けない。案内を出す
            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) v.loadDataWithBaseURL(null, OFFLINE_HTML, "text/html", "utf-8", null);
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            // 読書の「ファイルを開く」など。選んだファイルだけをページに渡す
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = cb;
                try {
                    startActivityForResult(params.createIntent(), PICK_FILE);
                } catch (ActivityNotFoundException e) {
                    fileCallback = null;
                    return false;
                }
                return true;
            }
        });

        setContentView(web);
        if (state != null) web.restoreState(state);
        else web.loadUrl(BASE);
    }

    static boolean isOwn(Uri u) {
        return u != null && "https".equals(u.getScheme()) && HOST.equals(u.getHost())
            && u.getPath() != null && u.getPath().startsWith(PATH);
    }

    // OneDrive につなぐときの Microsoft のサインイン画面。外のブラウザへ出すと、戻り先がこのアプリにならないので中で開く
    static boolean isSignIn(Uri u) {
        if (u == null || !"https".equals(u.getScheme()) || u.getHost() == null) return false;
        String h = u.getHost();
        return h.equals("login.microsoftonline.com") || h.equals("login.live.com") || h.equals("account.live.com")
            || h.equals("signup.live.com") || h.equals("login.microsoft.com") || h.equals("account.microsoft.com");
    }

    // ほかのサイトは外のブラウザで開く。http(s)・メール以外の形式（intent: など）は開かない
    void openOutside(Uri u) {
        String scheme = u.getScheme() == null ? "" : u.getScheme();
        if (!scheme.equals("https") && !scheme.equals("http") && !scheme.equals("mailto")) return;
        try {
            Intent i = new Intent(Intent.ACTION_VIEW, u);
            i.addCategory(Intent.CATEGORY_BROWSABLE);
            startActivity(i);
        } catch (ActivityNotFoundException ignored) {
        }
    }

    // ページへ結果を返す: window.__nativeDone(id, ok, 文字列)
    void done(final int id, final boolean ok, final String payload) {
        final String js = "window.__nativeDone&&window.__nativeDone(" + id + "," + ok + "," + JSONObject.quote(payload == null ? "" : payload) + ")";
        runOnUiThread(() -> web.evaluateJavascript(js, null));
    }

    // 端末のフォルダ（OneDrive アプリのフォルダなど）を読み書きする窓口。重い処理は Folder が別のスレッドで行う
    class Bridge {
        boolean ok() { return ownPage; }

        @JavascriptInterface
        public String folderInfo() {
            if (!ok()) return "{}";
            return folder.info();
        }

        @JavascriptInterface
        public void folderPick(final int id) {
            if (!ok()) return;
            runOnUiThread(() -> {
                pickId = id;
                Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
                i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                    | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION | Intent.FLAG_GRANT_PREFIX_URI_PERMISSION);
                try {
                    startActivityForResult(i, PICK_FOLDER);
                } catch (ActivityNotFoundException e) {
                    done(id, false, "この端末ではフォルダを選べません");
                }
            });
        }

        @JavascriptInterface
        public void folderUnlink() {
            if (ok()) folder.unlink();
        }

        @JavascriptInterface
        public void folderList(final int id, final String opts) {
            if (ok()) folder.run(id, () -> folder.list(opts));
        }

        @JavascriptInterface
        public void folderRead(final int id, final String docId) {
            if (ok()) folder.run(id, () -> folder.read(docId));
        }

        @JavascriptInterface
        public void folderStat(final int id, final String docId) {
            if (ok()) folder.run(id, () -> folder.stat(docId));
        }

        @JavascriptInterface
        public void folderWrite(final int id, final String path, final String docId, final String text) {
            if (ok()) folder.run(id, () -> folder.write(path, docId, text));
        }

        @JavascriptInterface
        public void folderDelete(final int id, final String docId) {
            if (ok()) folder.run(id, () -> folder.delete(docId));
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request == PICK_FOLDER) {
            Uri tree = result == RESULT_OK && data != null ? data.getData() : null;
            if (tree == null) { done(pickId, false, "cancel"); return; }
            try {
                done(pickId, true, folder.link(tree));
            } catch (Exception e) {
                done(pickId, false, "このフォルダは使えません（" + e.getMessage() + "）");
            }
            return;
        }
        if (request == PICK_FILE && fileCallback != null) {
            fileCallback.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
            fileCallback = null;
            return;
        }
        super.onActivityResult(request, result, data);
    }

    @Override
    public void onBackPressed() {
        web.evaluateJavascript(BACK_JS, value -> {
            if ("true".equals(value)) return;
            if (web.canGoBack()) web.goBack();
            else finish();
        });
    }

    @Override
    protected void onPause() {
        super.onPause();
        web.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    protected void onDestroy() {
        if (web != null) web.destroy();
        super.onDestroy();
    }
}
""")

w(f"{PKG_DIR}/Folder.java", r"""package app.pomnote;

import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.provider.DocumentsContract.Document;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

// ユーザーが「フォルダを選ぶ」画面で選んだフォルダ（OneDrive アプリのフォルダなど）を読み書きする。
// 許可はアプリが覚えておく（takePersistableUriPermission）。読むのは .md・.txt だけ
final class Folder {
    private static final long MAX = 5L * 1024 * 1024;
    private final MainActivity a;
    private final ContentResolver cr;
    private final SharedPreferences p;
    private final ExecutorService ex = Executors.newSingleThreadExecutor();

    interface Job { String run() throws Exception; }

    Folder(MainActivity a) {
        this.a = a;
        this.cr = a.getContentResolver();
        this.p = a.getSharedPreferences("folder", Context.MODE_PRIVATE);
    }

    void run(final int id, final Job job) {
        ex.execute(() -> {
            try {
                a.done(id, true, job.run());
            } catch (Exception e) {
                a.done(id, false, e.getMessage() == null ? e.toString() : e.getMessage());
            }
        });
    }

    private Uri tree() throws Exception {
        String s = p.getString("tree", null);
        if (s == null) throw new Exception("フォルダが選ばれていません");
        return Uri.parse(s);
    }

    String link(Uri tree) throws Exception {
        int f = Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION;
        cr.takePersistableUriPermission(tree, f);
        String old = p.getString("tree", null);
        if (old != null && !old.equals(tree.toString())) {
            try { cr.releasePersistableUriPermission(Uri.parse(old), f); } catch (Exception ignored) { }
        }
        String name = nameOf(tree);
        p.edit().putString("tree", tree.toString()).putString("name", name).apply();
        JSONObject o = new JSONObject();
        o.put("name", name);
        return o.toString();
    }

    void unlink() {
        String old = p.getString("tree", null);
        if (old != null) {
            try { cr.releasePersistableUriPermission(Uri.parse(old), Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION); } catch (Exception ignored) { }
        }
        p.edit().clear().apply();
    }

    String info() {
        try {
            JSONObject o = new JSONObject();
            String t = p.getString("tree", null);
            boolean linked = false;
            if (t != null) {
                for (android.content.UriPermission u : cr.getPersistedUriPermissions()) {
                    if (u.getUri().toString().equals(t) && u.isWritePermission()) linked = true;
                }
            }
            o.put("linked", linked);
            o.put("name", p.getString("name", ""));
            return o.toString();
        } catch (Exception e) {
            return "{}";
        }
    }

    private String nameOf(Uri tree) {
        String docId = DocumentsContract.getTreeDocumentId(tree);
        Uri u = DocumentsContract.buildDocumentUriUsingTree(tree, docId);
        try (Cursor c = cr.query(u, new String[]{Document.COLUMN_DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst()) return c.getString(0);
        } catch (Exception ignored) { }
        return "選んだフォルダ";
    }

    private static boolean text(String n) {
        String l = n.toLowerCase();
        return l.endsWith(".md") || l.endsWith(".txt");
    }

    // .md・.txt を全部数え上げる。[{p:パス, d:文書ID, s:大きさ, m:更新日時}]
    String list(String opts) throws Exception {
        JSONObject o = new JSONObject(opts);
        Set<String> exclude = new HashSet<>();
        JSONArray ex = o.optJSONArray("exclude");
        for (int i = 0; ex != null && i < ex.length(); i++) exclude.add(ex.getString(i));
        String secret = o.optString("secret", "【要保管】");
        Uri tree = tree();
        JSONArray out = new JSONArray();
        walk(tree, DocumentsContract.getTreeDocumentId(tree), "", exclude, secret, out, 0);
        return out.toString();
    }

    private void walk(Uri tree, String parent, String prefix, Set<String> exclude, String secret, JSONArray out, int depth) throws Exception {
        if (depth > 24) return;
        Uri kids = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parent);
        String[] cols = {Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE, Document.COLUMN_SIZE, Document.COLUMN_LAST_MODIFIED};
        try (Cursor c = cr.query(kids, cols, null, null, null)) {
            if (c == null) return;
            while (c.moveToNext()) {
                String id = c.getString(0), name = c.getString(1), mime = c.getString(2);
                if (name == null || name.startsWith(".") || name.contains(secret)) continue;
                if (Document.MIME_TYPE_DIR.equals(mime)) {
                    if (!exclude.contains(name)) walk(tree, id, prefix + name + "/", exclude, secret, out, depth + 1);
                } else if (text(name)) {
                    JSONObject f = new JSONObject();
                    f.put("p", prefix + name);
                    f.put("d", id);
                    f.put("s", c.isNull(3) ? 0 : c.getLong(3));
                    f.put("m", c.isNull(4) ? 0 : c.getLong(4));
                    out.put(f);
                }
            }
        }
    }

    private Uri doc(String docId) throws Exception {
        return DocumentsContract.buildDocumentUriUsingTree(tree(), docId);
    }

    String read(String docId) throws Exception {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        try (InputStream in = cr.openInputStream(doc(docId))) {
            if (in == null) throw new Exception("ファイルを開けません");
            byte[] buf = new byte[65536];
            int n;
            while ((n = in.read(buf)) > 0) {
                b.write(buf, 0, n);
                if (b.size() > MAX) throw new Exception("too large");
            }
        }
        try {
            return StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(b.toByteArray())).toString();
        } catch (CharacterCodingException e) {
            throw new Exception("not utf-8");
        }
    }

    String stat(String docId) throws Exception {
        try (Cursor c = cr.query(doc(docId), new String[]{Document.COLUMN_SIZE, Document.COLUMN_LAST_MODIFIED, Document.COLUMN_DISPLAY_NAME}, null, null, null)) {
            if (c == null || !c.moveToFirst()) return "null";
            JSONObject o = new JSONObject();
            o.put("s", c.isNull(0) ? 0 : c.getLong(0));
            o.put("m", c.isNull(1) ? 0 : c.getLong(1));
            o.put("n", c.getString(2));
            return o.toString();
        } catch (Exception e) {
            return "null";   // 消えている
        }
    }

    // 子の中から名前で探す。無ければ null
    private String child(Uri tree, String parent, String name) throws Exception {
        Uri kids = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parent);
        try (Cursor c = cr.query(kids, new String[]{Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME}, null, null, null)) {
            while (c != null && c.moveToNext()) if (name.equals(c.getString(1))) return c.getString(0);
        }
        return null;
    }

    // docId があれば上書き、無ければ path にフォルダごと作る。{d, s, m, p}
    String write(String path, String docId, String text) throws Exception {
        Uri tree = tree();
        String id = docId;
        String outPath = path;
        if (id == null || id.isEmpty()) {
            String[] parts = path.split("/");
            String parent = DocumentsContract.getTreeDocumentId(tree);
            for (int i = 0; i < parts.length - 1; i++) {
                String c = child(tree, parent, parts[i]);
                if (c == null) {
                    Uri made = DocumentsContract.createDocument(cr, DocumentsContract.buildDocumentUriUsingTree(tree, parent), Document.MIME_TYPE_DIR, parts[i]);
                    if (made == null) throw new Exception("フォルダを作れません: " + parts[i]);
                    c = DocumentsContract.getDocumentId(made);
                }
                parent = c;
            }
            String name = parts[parts.length - 1];
            if (child(tree, parent, name) != null) throw new Exception("同じ名前のファイルがすでにあります: " + path);
            String mime = name.toLowerCase().endsWith(".txt") ? "text/plain" : "application/octet-stream";
            Uri made = DocumentsContract.createDocument(cr, DocumentsContract.buildDocumentUriUsingTree(tree, parent), mime, name);
            if (made == null) throw new Exception("ファイルを作れません: " + path);
            id = DocumentsContract.getDocumentId(made);
        }
        Uri u = doc(id);
        OutputStream os;
        try {
            os = cr.openOutputStream(u, "wt");
        } catch (Exception e) {
            os = cr.openOutputStream(u, "w");
        }
        if (os == null) throw new Exception("書き込めません: " + path);
        try (OutputStream o = os) {
            o.write(text.getBytes(StandardCharsets.UTF_8));
        }
        JSONObject st = new JSONObject(stat(id).equals("null") ? "{}" : stat(id));
        String n = st.optString("n", "");
        if (!n.isEmpty() && !path.endsWith("/" + n) && !path.equals(n)) {
            int k = path.lastIndexOf('/');
            outPath = (k >= 0 ? path.substring(0, k + 1) : "") + n;   // 端末側が名前を変えたとき
        }
        JSONObject r = new JSONObject();
        r.put("d", id);
        r.put("s", st.optLong("s", text.getBytes(StandardCharsets.UTF_8).length));
        r.put("m", st.optLong("m", System.currentTimeMillis()));
        r.put("p", outPath);
        return r.toString();
    }

    String delete(String docId) throws Exception {
        try {
            DocumentsContract.deleteDocument(cr, doc(docId));
        } catch (java.io.FileNotFoundException ignored) {
            // すでに無い
        }
        return "ok";
    }
}
""")

# ---------------------------------------------------------------- res
w(f"{RES}/values/styles.xml", r"""<?xml version="1.0" encoding="utf-8"?>
<resources>
    <style name="AppTheme" parent="@android:style/Theme.Material.Light.NoActionBar">
        <item name="android:windowBackground">@color/paper</item>
        <item name="android:statusBarColor">@color/paper</item>
        <item name="android:navigationBarColor">@color/paper</item>
    </style>
</resources>
""")
w(f"{RES}/values/colors.xml", r"""<?xml version="1.0" encoding="utf-8"?>
<resources>
    <color name="paper">#FBF9F3</color>
</resources>
""")

# ランチャーアイコンは、公開中のアプリのアイコンをそのまま使う。
# Android 8 以降は、端末の形（丸・角丸など）に切り抜かれるアダプティブアイコン。
# 前景には「端末が切り抜く前提」で絵を内側に収めた maskable-512.png を使う
os.makedirs(os.path.join(ROOT, RES, "mipmap-xxxhdpi"), exist_ok=True)
urllib.request.urlretrieve(SITE + "icons/icon-192.png", os.path.join(ROOT, RES, "mipmap-xxxhdpi", "ic_launcher.png"))
urllib.request.urlretrieve(SITE + "icons/maskable-512.png", os.path.join(ROOT, RES, "mipmap-xxxhdpi", "ic_launcher_fg.png"))
w(f"{RES}/mipmap-anydpi-v26/ic_launcher.xml", r"""<?xml version="1.0" encoding="utf-8"?>
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@color/paper" />
    <foreground android:drawable="@mipmap/ic_launcher_fg" />
</adaptive-icon>
""")

# ---------------------------------------------------------------- emulator test
# エミュレータ上で、インストール → 起動 → 画面撮影 までを試す（CI 用）
w("emu.sh", r"""#!/bin/bash
set -x
APK=app/build/outputs/apk/release/app-release.apk
{
  adb install -r "$APK"
  adb shell dumpsys package app.pomnote | grep -E "versionName|versionCode|targetSdk|minSdk|requested permissions|android.permission" | head -12
  # エミュレータのネットがつながるまで待つ（最大2分）
  for i in $(seq 1 24); do
    adb shell ping -c 1 -W 3 aji-daze.github.io > /dev/null 2>&1 && { echo "network ready after $i tries"; break; }
    sleep 5
  done
  adb logcat -c
  adb shell am start -W -n app.pomnote/.MainActivity
  sleep 30
  echo "pid: $(adb shell pidof app.pomnote)"
} > emu.log 2>&1
adb exec-out screencap -p > shot-app.png || true
# アプリ一覧を開いて、アイコンの見え方を撮る
adb shell input keyevent KEYCODE_HOME; sleep 2
SIZE=$(adb shell wm size | grep -o '[0-9]*x[0-9]*' | tail -1); W=${SIZE%x*}; H=${SIZE#*x}
adb shell input swipe $((W/2)) $((H*85/100)) $((W/2)) $((H*20/100)) 400; sleep 3
adb exec-out screencap -p > shot-home.png || true
adb logcat -d -b crash > crash.log 2>&1 || true
adb logcat -d | grep -iE "chromium|pomnote|AndroidRuntime" | tail -80 >> emu.log || true
""")

print("generated", PKG)

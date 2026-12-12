package app.lecturelibrary;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;

import java.util.HashSet;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Оболочка вокруг сайта с лекциями: открывает его адрес (BuildConfig.SERVER_URL) во встроенном браузере.
 * Вся логика, вход и права доступа остаются на сервере, поэтому приложение и сайт всегда показывают одно и то же.
 * Мост между страницей и приложением (addJavascriptInterface) намеренно не делается: страница не может вызывать
 * код приложения.
 */
public class MainActivity extends Activity {

    private static final int REQ_FILE = 1001;
    private static final int BG = 0xFF0B1021;
    private static final int MATCH = ViewGroup.LayoutParams.MATCH_PARENT;
    private static final Pattern UTF8_NAME = Pattern.compile("filename\\*=UTF-8''([^;]+)", Pattern.CASE_INSENSITIVE);

    private String serverUrl;   // адрес сайта без завершающего «/»
    private Uri serverUri;
    private FrameLayout root;
    private WebView web;
    private View customView;                                  // видео на весь экран
    private WebChromeClient.CustomViewCallback customViewCallback;
    private ValueCallback<Uri[]> fileCallback;                // выбор файла (преподаватель прикрепляет к лекции)
    private final Set<Long> downloads = new HashSet<>();      // скачивания, начатые из приложения
    private final Set<Long> updates = new HashSet<>();        // из них — обновления самого приложения (APK)

    // Файл скачан — открываем его в подходящей программе (PDF-просмотрщик и т. п.)
    private final BroadcastReceiver onDownloadDone = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            long id = intent.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1L);
            boolean isApk = updates.remove(id);
            if (!downloads.remove(id)) {
                return;
            }
            DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            Uri uri = dm.getUriForDownloadedFile(id);
            if (uri == null) {
                toast(R.string.download_failed);
                return;
            }
            if (isApk) {
                toast(R.string.update_ready);
            }
            Intent view = new Intent(Intent.ACTION_VIEW);
            view.setDataAndType(uri, isApk ? "application/vnd.android.package-archive"
                    : dm.getMimeTypeForDownloadedFile(id));
            view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            try {
                startActivity(view);
            } catch (ActivityNotFoundException e) {
                toast(isApk ? R.string.update_no_installer : R.string.no_viewer);
            }
        }
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        serverUrl = BuildConfig.SERVER_URL.trim().replaceAll("/+$", "");
        serverUri = Uri.parse(serverUrl);

        getWindow().setStatusBarColor(BG);
        getWindow().setNavigationBarColor(BG);
        root = new FrameLayout(this);
        root.setBackgroundColor(BG);
        web = new WebView(this);
        web.setBackgroundColor(BG);
        root.addView(web, new FrameLayout.LayoutParams(MATCH, MATCH));
        setContentView(root);

        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG);
        configureWebView();

        IntentFilter filter = new IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(onDownloadDone, filter, Context.RECEIVER_EXPORTED);
        } else {
            registerReceiver(onDownloadDone, filter);
        }

        if (state == null || web.restoreState(state) == null) {
            web.loadUrl(startUrl(getIntent()));
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void configureWebView() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);          // файлы телефона странице недоступны (assets приложения это не затрагивает)
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setSupportMultipleWindows(false);
        s.setJavaScriptCanOpenWindowsAutomatically(false);
        // Страница узнаёт, что открыта в приложении, и его версию: так она показывает «Доступно обновление»
        s.setUserAgentString(s.getUserAgentString() + " LecturePortalApp/" + BuildConfig.APP_VERSION);

        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(web, true);   // нужно видеоплеерам RuTube / VK / YouTube во вложенных рамках

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return handleNavigation(request.getUrl(), request.isForMainFrame());
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (!request.isForMainFrame()) {
                    return;
                }
                int code = error.getErrorCode();
                if (code == ERROR_HOST_LOOKUP || code == ERROR_CONNECT || code == ERROR_IO || code == ERROR_TIMEOUT) {
                    view.loadUrl("file:///android_asset/offline.html");
                }
            }

            // Если процесс отрисовки страницы упал (мало памяти), не закрываем приложение, а создаём экран заново
            @Override
            public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                runOnUiThread(MainActivity.this::recreate);
                return true;
            }
        });

        web.setDownloadListener((url, userAgent, contentDisposition, mimeType, contentLength) -> {
            Uri u = Uri.parse(url);
            if (!isOwn(u)) {
                openExternal(u);   // чужие адреса — в браузер
            } else if ("/download/app.apk".equals(u.getPath())) {
                startDownload(url, userAgent, contentDisposition, "application/vnd.android.package-archive", true);
            } else {
                startDownload(url, userAgent, contentDisposition, mimeType, false);
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onShowCustomView(View view, CustomViewCallback callback) {
                showCustomView(view, callback);
            }

            @Override
            public void onHideCustomView() {
                hideCustomView();
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (fileCallback != null) {
                    fileCallback.onReceiveValue(null);
                }
                fileCallback = callback;
                try {
                    startActivityForResult(params.createIntent(), REQ_FILE);
                } catch (ActivityNotFoundException e) {
                    fileCallback = null;
                    callback.onReceiveValue(null);
                    toast(R.string.no_picker);
                }
                return true;
            }
        });
    }

    /** Свой ли это адрес: тот же протокол, сервер и порт, что в SERVER_URL. */
    private boolean isOwn(Uri u) {
        return u != null
                && u.getScheme() != null && u.getScheme().equalsIgnoreCase(serverUri.getScheme())
                && u.getHost() != null && u.getHost().equalsIgnoreCase(serverUri.getHost())
                && u.getPort() == serverUri.getPort();
    }

    private String startUrl(Intent intent) {
        Uri d = intent == null ? null : intent.getData();
        return (d != null && isOwn(d)) ? d.toString() : serverUrl + "/";
    }

    /** true — приложение само обработало переход, WebView ничего не загружает. */
    private boolean handleNavigation(Uri u, boolean mainFrame) {
        if (!mainFrame) {
            return false;   // рамки с видео внутри страницы грузятся как обычно
        }
        String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase();
        if (scheme.equals("app") && "retry".equals(u.getHost())) {
            web.loadUrl(serverUrl + "/");
            return true;
        }
        if (isOwn(u)) {
            if ("/download/app.apk".equals(u.getPath())) {
                startDownload(u.toString(), null, null, "application/vnd.android.package-archive", true);
                return true;
            }
            return false;
        }
        if (scheme.equals("http") || scheme.equals("https") || scheme.equals("mailto") || scheme.equals("tel")) {
            openExternal(u);
        }
        return true;   // всё остальное (intent:, file:, javascript:) блокируем
    }

    private void openExternal(Uri u) {
        Intent view = new Intent(Intent.ACTION_VIEW, u);
        try {
            if (isOwn(u) && "/download/app.apk".equals(u.getPath())) {
                // Ссылку на APK нельзя отдавать своей же оболочке: она снова откроет её внутри и зациклится.
                // Показываем выбор, но без нашего приложения — останется браузер или менеджер загрузок.
                Intent chooser = Intent.createChooser(view, null);
                chooser.putExtra(Intent.EXTRA_EXCLUDE_COMPONENTS,
                        new ComponentName[]{new ComponentName(this, MainActivity.class)});
                startActivity(chooser);
            } else {
                startActivity(view);
            }
        } catch (ActivityNotFoundException e) {
            // некому открыть — ничего не делаем
        }
    }

    private void startDownload(String url, String userAgent, String disposition, String mime, boolean isApk) {
        try {
            String name = fileName(url, disposition, mime);
            DownloadManager.Request r = new DownloadManager.Request(Uri.parse(url));
            r.setTitle(name);
            if (mime != null && !mime.isEmpty()) {
                r.setMimeType(mime);
            }
            String cookie = CookieManager.getInstance().getCookie(url);   // вход пользователя, без него сервер ответит 401
            if (cookie != null) {
                r.addRequestHeader("Cookie", cookie);
            }
            if (userAgent != null) {
                r.addRequestHeader("User-Agent", userAgent);
            }
            r.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            r.setDestinationInExternalFilesDir(this, Environment.DIRECTORY_DOWNLOADS, name);
            DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            long id = dm.enqueue(r);
            downloads.add(id);
            if (isApk) {
                updates.add(id);
            }
            toast(isApk ? R.string.update_started : R.string.download_started);
        } catch (RuntimeException e) {
            toast(R.string.download_failed);
        }
    }

    /** Имя файла из заголовка сервера (там есть русское имя в виде filename*=UTF-8''...). */
    private static String fileName(String url, String disposition, String mime) {
        if (disposition != null) {
            Matcher m = UTF8_NAME.matcher(disposition);
            if (m.find()) {
                String n = Uri.decode(m.group(1).trim()).replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "_").trim();
                if (!n.isEmpty()) {
                    return n;
                }
            }
        }
        return URLUtil.guessFileName(url, disposition, mime);
    }

    private void showCustomView(View view, WebChromeClient.CustomViewCallback callback) {
        if (customView != null) {
            callback.onCustomViewHidden();
            return;
        }
        customView = view;
        customViewCallback = callback;
        web.setVisibility(View.GONE);
        root.addView(view, new FrameLayout.LayoutParams(MATCH, MATCH));
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
    }

    private void hideCustomView() {
        if (customView == null) {
            return;
        }
        root.removeView(customView);
        customView = null;
        web.setVisibility(View.VISIBLE);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_VISIBLE);
        if (customViewCallback != null) {
            customViewCallback.onCustomViewHidden();
            customViewCallback = null;
        }
    }

    private void toast(int resId) {
        Toast.makeText(this, resId, Toast.LENGTH_LONG).show();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_FILE) {
            if (fileCallback != null) {
                fileCallback.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data));
                fileCallback = null;
            }
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        Uri d = intent.getData();
        if (d != null && isOwn(d)) {
            web.loadUrl(d.toString());
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    protected void onPause() {
        CookieManager.getInstance().flush();   // сохраняем вход на диск сразу
        web.onPause();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override
    protected void onDestroy() {
        unregisterReceiver(onDownloadDone);
        if (fileCallback != null) {
            fileCallback.onReceiveValue(null);
            fileCallback = null;
        }
        root.removeView(web);
        web.destroy();
        super.onDestroy();
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (customView != null) {
            hideCustomView();
        } else if (web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }
}

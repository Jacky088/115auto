package io.github.jacky088.autosave115

import android.annotation.SuppressLint
import android.app.DownloadManager
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Color
import android.net.Uri
import android.net.http.SslError
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.SslErrorHandler
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout
import java.io.ByteArrayInputStream
import java.net.URL
import java.net.URLEncoder
import java.util.Locale

/**
 * WebView 壳：加载用户部署的面板地址，业务全部在服务端。
 *
 * 首次启动输入服务器地址（存本地），之后直接进入面板。
 * 登录态由 WebView Cookie 承载（与浏览器一致，登录一次持续有效）。
 * 错误页通过内部协议 autosave115://retry / autosave115://setup 与原生交互。
 */
class MainActivity : ComponentActivity() {

    private companion object {
        const val PREFS = "shell"
        const val KEY_URL = "server_url"
        const val KEY_LAST_INPUT = "last_input"
        const val DEEP_SETUP = "autosave115://setup"
        const val DEEP_RETRY = "autosave115://retry"
        val ALLOWED_EXTERNAL_SCHEMES = setOf("http", "https", "mailto", "tel", "sms", "tg")
    }

    private var webView: WebView? = null
    private var swipeRefreshLayout: SwipeRefreshLayout? = null
    @Volatile
    private var serverUrl: String? = null
    @Volatile
    private var lastFailedUrl: String? = null
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private var lastTopInsetPx: Int = 0
    private var lastBackPressedMs: Long = 0L
    private var pendingShareQuery: String? = null

    private val prefs by lazy { getSharedPreferences(PREFS, Context.MODE_PRIVATE) }

    private val fileChooser = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val uris = WebChromeClient.FileChooserParams.parseResult(result.resultCode, result.data)
        filePathCallback?.onReceiveValue(uris ?: arrayOf())
        filePathCallback = null
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // 1. 全屏延伸到摄像头挖孔/刘海屏区域（消除顶部灰色/黑色遮挡条）
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            window.attributes.layoutInDisplayCutoutMode =
                WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }

        // 2. 启用 Edge-to-Edge 沉浸式全屏布局与透明系统状态栏/导航栏
        WindowCompat.setDecorFitsSystemWindows(window, false)
        window.statusBarColor = Color.TRANSPARENT
        window.navigationBarColor = Color.TRANSPARENT

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            window.isStatusBarContrastEnforced = false
            window.isNavigationBarContrastEnforced = false
        }

        // 3. 按系统深浅色模式设置状态栏/导航栏图标对比度，消除深色模式首屏闪白
        val isNight = isSystemDarkMode()
        val insetsController = WindowCompat.getInsetsController(window, window.decorView)
        insetsController.isAppearanceLightStatusBars = !isNight
        insetsController.isAppearanceLightNavigationBars = !isNight

        pendingShareQuery = extractShareQuery(intent)
        val saved = prefs.getString(KEY_URL, null)
        if (saved.isNullOrEmpty()) showSetup() else loadPanel(saved)

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                val wv = webView
                if (wv != null && wv.canGoBack()) {
                    wv.goBack()
                    return
                }
                val now = System.currentTimeMillis()
                if (now - lastBackPressedMs < 2000L) {
                    finish()
                } else {
                    lastBackPressedMs = now
                    Toast.makeText(this@MainActivity, "再按一次退出应用", Toast.LENGTH_SHORT).show()
                }
            }
        })
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        val query = extractShareQuery(intent) ?: return
        val base = serverUrl ?: prefs.getString(KEY_URL, null)
        if (base.isNullOrEmpty()) {
            pendingShareQuery = query
            Toast.makeText(this, "请先连接服务器，连接后将自动打开手动转存", Toast.LENGTH_SHORT).show()
        } else {
            val targetUrl = "$base/#/transfers?$query"
            val wv = webView
            if (wv != null) wv.loadUrl(targetUrl) else {
                pendingShareQuery = query
                loadPanel(base)
            }
        }
    }

    private fun isSystemDarkMode(): Boolean =
        (resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES

    private fun extractShareQuery(intent: Intent?): String? {
        if (intent?.action != Intent.ACTION_SEND) return null
        if (intent.type?.startsWith("text/") != true) return null
        val text = intent.getStringExtra(Intent.EXTRA_TEXT)?.trim().orEmpty()
        val subject = intent.getStringExtra(Intent.EXTRA_SUBJECT)?.trim().orEmpty()
        if (text.isEmpty() && subject.isEmpty()) return null
        val parts = mutableListOf<String>()
        if (subject.isNotEmpty()) parts.add("share_title=${URLEncoder.encode(subject, "UTF-8")}")
        if (text.isNotEmpty()) parts.add("share_text=${URLEncoder.encode(text, "UTF-8")}")
        return parts.joinToString("&")
    }

    override fun onPause() {
        CookieManager.getInstance().flush() // 会话 Cookie 落盘，重启不掉登录
        super.onPause()
    }

    // ---------- 首次启动：输入服务器地址 ----------

    private fun showSetup() {
        swipeRefreshLayout?.removeAllViews()
        swipeRefreshLayout = null
        webView?.let { old ->
            try {
                old.stopLoading()
                old.loadUrl("about:blank")
                old.clearHistory()
                old.removeAllViews()
                old.destroy()
            } catch (_: Exception) { }
        }
        webView = null
        val previousUrl = prefs.getString(KEY_URL, null)
        val isNight = isSystemDarkMode()
        val bgColor = if (isNight) Color.parseColor("#0d1324") else Color.WHITE
        val titleColor = if (isNight) Color.parseColor("#f1f5f9") else Color.parseColor("#1e2a44")
        val subColor = if (isNight) Color.parseColor("#94a3b8") else Color.parseColor("#6b7a99")
        val inputBg = if (isNight) Color.parseColor("#162038") else Color.parseColor("#f5f7fc")
        val density = resources.displayMetrics.density
        fun dp(v: Int) = (v * density).toInt()

        val title = TextView(this).apply {
            text = getString(R.string.app_name)
            textSize = 24f
            gravity = Gravity.CENTER
            setTextColor(titleColor)
        }
        val subtitle = TextView(this).apply {
            text = "输入你部署的面板地址\n推荐 HTTPS，如 https://pan.example.com"
            textSize = 14f
            gravity = Gravity.CENTER
            setTextColor(subColor)
            setPadding(0, dp(8), 0, dp(20))
        }
        val input = EditText(this).apply {
            hint = "https://pan.example.com"
            inputType = InputType.TYPE_TEXT_VARIATION_URI
            setText(prefs.getString(KEY_LAST_INPUT, ""))
            setTextColor(titleColor)
            setHintTextColor(subColor)
            setBackgroundColor(inputBg)
            setPadding(dp(12), dp(10), dp(12), dp(10))
            setSingleLine()
        }
        val error = TextView(this).apply {
            setTextColor(Color.parseColor("#e05252"))
            textSize = 13f
            setPadding(0, dp(8), 0, 0)
            visibility = View.GONE
        }
        val note = TextView(this).apply {
            text = "地址即浏览器访问面板的网址；登录态将保存在本应用内"
            textSize = 13f
            gravity = Gravity.CENTER
            setTextColor(subColor)
            setPadding(0, dp(16), 0, 0)
        }
        val connect = Button(this).apply {
            text = "连 接"
            setBackgroundColor(Color.parseColor("#4f6bff"))
            setTextColor(Color.WHITE)
            setPadding(0, dp(12), 0, dp(12))
            setOnClickListener {
                val raw = input.text.toString().trim()
                val url = normalizeUrl(raw)
                if (url == null) {
                    error.text = "地址无效：请输入 http(s):// 开头的完整网址"
                    error.visibility = View.VISIBLE
                    return@setOnClickListener
                }
                error.visibility = View.GONE
                // 仅当确认切换为不同 origin 的新地址时才清理旧站点 Cookie，避免误点「更换地址」丢失登录态
                val prevOrigin = previousUrl?.let { originOf(Uri.parse(it)) }
                val newOrigin = originOf(Uri.parse(url))
                if (prevOrigin != null && newOrigin != prevOrigin) {
                    try {
                        CookieManager.getInstance().removeAllCookies(null)
                        CookieManager.getInstance().flush()
                    } catch (_: Exception) { }
                }
                prefs.edit().putString(KEY_URL, url).putString(KEY_LAST_INPUT, raw).apply()
                loadPanel(url)
            }
        }

        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
        }
        box.addView(title)
        box.addView(subtitle)
        box.addView(input, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        box.addView(error)
        box.addView(connect, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(44)).apply {
            topMargin = dp(20)
        })
        box.addView(note, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(dp(28), dp(24), dp(28), dp(24))
            setBackgroundColor(bgColor)
        }
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val sysBars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
            v.setPadding(dp(28), sysBars.top + dp(24), dp(28), sysBars.bottom + dp(24))
            insets
        }
        root.addView(box)
        setContentView(root)
    }

    private fun normalizeUrl(raw: String): String? {
        var t = raw.trim()
        if (t.isEmpty()) return null
        if (!t.startsWith("http://", ignoreCase = true) && !t.startsWith("https://", ignoreCase = true)) {
            t = "https://$t"
        }
        return try {
            val u = URL(t)
            if (u.protocol.lowercase(Locale.ROOT) !in setOf("http", "https")) return null
            if (u.host.isNullOrBlank() || u.userInfo != null) return null
            if (u.port == 0 || u.port > 65535) return null
            t.trimEnd('/')
        } catch (e: Exception) {
            null
        }
    }

    // ---------- 面板加载 ----------

    @SuppressLint("SetJavaScriptEnabled")
    private fun loadPanel(url: String) {
        serverUrl = url
        val density = resources.displayMetrics.density
        val wv = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.cacheMode = WebSettings.LOAD_DEFAULT
            settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            settings.javaScriptCanOpenWindowsAutomatically = false
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            webViewClient = PanelClient()
            webChromeClient = PanelChrome()
            setDownloadListener { link, agent, disposition, mime, _ ->
                download(link, agent, disposition, mime)
            }
        }
        wv.addJavascriptInterface(AndroidBridge(), "AndroidBridge")
        val cookieManager = CookieManager.getInstance()
        cookieManager.setAcceptCookie(true)
        // 面板与接口同源，无需第三方 Cookie；关闭可避免外部资源携带会话上下文
        cookieManager.setAcceptThirdPartyCookies(wv, false)

        // 保留 SwipeRefreshLayout 作为外层 Insets 容器，但禁用原生下拉手势：
        // Web 前端采用内部滚动容器（el-main），原生 scrollY 恒为 0 会误劫持任意位置的下滑手势；
        // 统一交由前端极光玻璃下拉刷新接管，精准校验滚动顶部且避免整页白屏重载。
        val swipe = SwipeRefreshLayout(this).apply {
            isEnabled = false
            setColorSchemeColors(Color.parseColor("#4f6bff"))
            setOnRefreshListener {
                webView?.reload()
            }
            setOnChildScrollUpCallback { _, _ -> true }
            // 初始设置指示器位移（避开沉浸式全屏状态栏与挖孔区域）
            val resId = resources.getIdentifier("status_bar_height", "dimen", "android")
            val statusBarPx = if (resId > 0) resources.getDimensionPixelSize(resId) else (24 * density).toInt()
            setProgressViewOffset(false, statusBarPx, statusBarPx + (56 * density).toInt())

            addView(wv, ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            ))
        }

        // 实时捕获状态栏 + 摄像头挖孔物理高度 + 软键盘 IME 底部高度，保证 Edge-to-Edge 下键盘不遮挡输入框
        ViewCompat.setOnApplyWindowInsetsListener(swipe) { v, insets ->
            val topBars = insets.getInsets(
                WindowInsetsCompat.Type.statusBars() or WindowInsetsCompat.Type.displayCutout()
            )
            if (topBars.top > 0) {
                lastTopInsetPx = topBars.top
                applyStatusBarSpacing(wv, swipe, topBars.top)
            }
            val imeInsets = insets.getInsets(WindowInsetsCompat.Type.ime())
            val navInsets = insets.getInsets(WindowInsetsCompat.Type.navigationBars())
            val bottomPad = maxOf(imeInsets.bottom, navInsets.bottom)
            v.setPadding(0, 0, 0, bottomPad)
            insets
        }

        webView = wv
        swipeRefreshLayout = swipe
        setContentView(swipe)
        val initialShare = pendingShareQuery
        pendingShareQuery = null
        val entryUrl = if (!initialShare.isNullOrEmpty()) "$url/#/transfers?$initialShare" else url
        wv.loadUrl(entryUrl)
    }

    // 独立嵌套类，便于 proguard-rules.pro 精准保留防 R8 混淆
    private inner class AndroidBridge {
        @android.webkit.JavascriptInterface
        fun setDarkMode(isDark: Boolean) {
            runOnUiThread {
                val current = webView?.url ?: return@runOnUiThread
                val base = serverUrl ?: return@runOnUiThread
                val currentOrigin = originOf(Uri.parse(current)) ?: return@runOnUiThread
                val baseOrigin = originOf(Uri.parse(base)) ?: return@runOnUiThread
                if (currentOrigin != baseOrigin) return@runOnUiThread
                val controller = WindowCompat.getInsetsController(window, window.decorView)
                controller.isAppearanceLightStatusBars = !isDark
                controller.isAppearanceLightNavigationBars = !isDark
            }
        }
    }

    private data class WebOrigin(val scheme: String, val host: String, val port: Int)

    private fun originOf(uri: Uri): WebOrigin? {
        val scheme = uri.scheme?.lowercase(Locale.ROOT) ?: return null
        if (scheme != "http" && scheme != "https") return null
        val host = uri.host?.lowercase(Locale.ROOT)?.takeIf { it.isNotBlank() } ?: return null
        val port = when {
            uri.port != -1 -> uri.port
            scheme == "https" -> 443
            else -> 80
        }
        return WebOrigin(scheme, host, port)
    }

    private fun isSameOrigin(uri: Uri): Boolean {
        val base = serverUrl?.let { originOf(Uri.parse(it)) } ?: return false
        val target = originOf(uri) ?: return false
        return base == target
    }

    private fun blockedResponse(): WebResourceResponse =
        WebResourceResponse(
            "text/plain",
            "utf-8",
            403,
            "Forbidden",
            emptyMap<String, String>(),
            ByteArrayInputStream(ByteArray(0))
        )

    private fun openExternal(target: Uri): Boolean {
        val scheme = target.scheme?.lowercase(Locale.ROOT) ?: return true
        if (scheme !in ALLOWED_EXTERNAL_SCHEMES) {
            Toast.makeText(this, "不支持打开此类型链接", Toast.LENGTH_SHORT).show()
            return true
        }
        return try {
            startActivity(Intent(Intent.ACTION_VIEW, target))
            true
        } catch (e: Exception) {
            Toast.makeText(this, "无法打开链接", Toast.LENGTH_SHORT).show()
            true
        }
    }

    private fun download(link: String, agent: String, disposition: String, mime: String) {
        val target = Uri.parse(link)
        if (originOf(target) == null) {
            Toast.makeText(this, "已拦截不安全的下载链接", Toast.LENGTH_SHORT).show()
            return
        }
        if (!isSameOrigin(target)) {
            openExternal(target)
            return
        }
        try {
            val req = DownloadManager.Request(target).apply {
                addRequestHeader("User-Agent", agent)
                CookieManager.getInstance().getCookie(link)?.let { addRequestHeader("Cookie", it) }
                setMimeType(mime)
                setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                val guessedName = URLUtil.guessFileName(link, disposition, mime)
                if (guessedName.isNotBlank()) {
                    setTitle(guessedName)
                }
            }
            (getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager).enqueue(req)
            Toast.makeText(this, "已开始下载", Toast.LENGTH_SHORT).show()
        } catch (e: Exception) {
            Toast.makeText(this, "下载失败: ${e.message ?: "未知错误"}", Toast.LENGTH_SHORT).show()
        }
    }

    // ---------- WebView 客户端 ----------

    private fun applyStatusBarSpacing(view: WebView?, swipe: SwipeRefreshLayout?, px: Int) {
        val density = resources.displayMetrics.density
        // 物理状态栏/挖孔高度基础上额外增加 6dp 呼吸间距，避免顶栏图标贴近状态栏
        val dp = kotlin.math.ceil(px / density).toInt() + 6
        view?.evaluateJavascript(
            "document.documentElement.style.setProperty('--android-status-bar-height', '${dp}px');",
            null
        )
        swipe?.setProgressViewOffset(false, px, px + (56 * density).toInt())
    }

    private inner class PanelClient : WebViewClient() {
        override fun shouldOverrideUrlLoading(
            view: WebView,
            request: WebResourceRequest
        ): Boolean {
            val target = request.url
            // 内部协议：错误页交互
            when (target.scheme?.lowercase(Locale.ROOT)) {
                "autosave115" -> {
                    when (target.host) {
                        "retry" -> {
                            val retryTarget = lastFailedUrl ?: serverUrl
                            lastFailedUrl = null
                            if (!retryTarget.isNullOrBlank()) {
                                webView?.loadUrl(retryTarget)
                            } else {
                                webView?.reload()
                            }
                        }
                        "setup" -> {
                            lastFailedUrl = null
                            prefs.edit().remove(KEY_URL).apply().also { showSetup() }
                        }
                    }
                    return true
                }
                "http", "https" -> Unit
                else -> return openExternal(target) // t.me / mailto 等仅白名单外部协议
            }
            // 严格同源（scheme + host + port）留在壳内；站外链接交系统浏览器
            if (isSameOrigin(target)) return false
            return openExternal(target)
        }

        override fun shouldInterceptRequest(
            view: WebView,
            request: WebResourceRequest
        ): WebResourceResponse? {
            val uri = request.url
            val scheme = uri.scheme?.lowercase(Locale.ROOT)
            if (scheme != "http" && scheme != "ws") return null
            // originOf 仅解析 http/https；对 ws:// 按等价 http:// 校验 host 与端口，
            // 既放行局域网 HTTP 部署的同源实时日志 WS，又阻止 HTTPS 页面降级走明文 ws://
            val checkUri = if (scheme == "ws") uri.buildUpon().scheme("http").build() else uri
            return if (isSameOrigin(checkUri)) null else blockedResponse()
        }

        override fun onReceivedError(
            view: WebView,
            request: WebResourceRequest,
            error: WebResourceError
        ) {
            if (!request.isForMainFrame) return
            swipeRefreshLayout?.isRefreshing = false
            val failed = request.url.toString()
            if (isSameOrigin(request.url)) {
                lastFailedUrl = failed
            }
            showNetError(failed, error.description?.toString() ?: "连接失败")
        }

        override fun onReceivedSslError(
            view: WebView,
            handler: SslErrorHandler,
            error: SslError
        ) {
            // 严禁静默 handler.proceed() 绕过证书校验；取消加载并给出清晰说明页
            handler.cancel()
            swipeRefreshLayout?.isRefreshing = false
            val failed = error.url ?: serverUrl.orEmpty()
            showNetError(
                failed,
                "HTTPS 证书不受信任（代码 ${error.primaryError}）。请检查服务器证书是否有效、未过期，或改用受信任证书 / 局域网 HTTP。",
                title = "SSL 证书校验失败"
            )
        }

        override fun onPageFinished(view: WebView?, url: String?) {
            super.onPageFinished(view, url)
            swipeRefreshLayout?.isRefreshing = false
            // 将 Android 物理状态栏/挖孔高度安全注入 WebView CSS 变量，确保顶栏精准沉浸避让
            val rootInsets = view?.let { ViewCompat.getRootWindowInsets(it) }
                ?.getInsets(WindowInsetsCompat.Type.statusBars() or WindowInsetsCompat.Type.displayCutout())
            val resId = resources.getIdentifier("status_bar_height", "dimen", "android")
            val dimenPx = if (resId > 0) resources.getDimensionPixelSize(resId) else 0
            val px = maxOf(lastTopInsetPx, rootInsets?.top ?: 0, dimenPx)
            if (px > 0) {
                applyStatusBarSpacing(view, swipeRefreshLayout, px)
            }
        }

    }

    private fun showNetError(failedUrl: String, reason: String, title: String = "无法连接服务器") {
        val escTitle = title.replace("&", "&amp;").replace("<", "&lt;")
        val esc = reason.replace("&", "&amp;").replace("<", "&lt;")
        val isNight = isSystemDarkMode()
        val bg = if (isNight) "#0d1324" else "#f2f5fd"
        val fg = if (isNight) "#f1f5f9" else "#1e2a44"
        val muted = if (isNight) "#94a3b8" else "#6b7a99"
        val setupBg = if (isNight) "#1e2a44" else "#e8ecfd"
        val setupFg = if (isNight) "#a5b4fc" else "#3d54e8"
        val html = """
            <html><head><meta name="viewport" content="width=device-width, initial-scale=1">
            <style>
              body { font-family: sans-serif; background:$bg; color:$fg;
                     display:flex; flex-direction:column; justify-content:center;
                     align-items:center; height:92vh; margin:0; padding:0 24px; text-align:center; }
              h3 { margin:0 0 8px; }
              p { color:$muted; font-size:13px; word-break:break-all; line-height:1.5; }
              a { display:inline-block; margin:10px 6px 0; padding:10px 22px; border-radius:10px;
                  text-decoration:none; font-size:14px; }
              .retry { background:#4f6bff; color:#fff; }
              .setup { background:$setupBg; color:$setupFg; }
            </style></head><body>
            <h3>$escTitle</h3>
            <p>$esc</p>
            <p><a class="retry" href="$DEEP_RETRY">重新连接</a>
               <a class="setup" href="$DEEP_SETUP">更换地址</a></p>
            </body></html>
        """.trimIndent()
        webView?.loadDataWithBaseURL(null, html, "text/html", "utf-8", failedUrl)
    }

    // ---------- 文件选择 / 下载 ----------

    private inner class PanelChrome : WebChromeClient() {
        override fun onShowFileChooser(
            webView: WebView,
            callback: ValueCallback<Array<Uri>>,
            params: FileChooserParams
        ): Boolean {
            filePathCallback?.onReceiveValue(arrayOf())
            filePathCallback = callback
            val intent = params.createIntent().apply {
                addCategory(Intent.CATEGORY_OPENABLE)
            }
            try {
                fileChooser.launch(intent)
                return true
            } catch (e: Exception) {
                filePathCallback = null
                return false
            }
        }
    }

    // ---------- 生命周期 ----------

    override fun onDestroy() {
        swipeRefreshLayout?.removeAllViews()
        swipeRefreshLayout = null
        webView?.apply {
            loadUrl("about:blank")
            (parent as? ViewGroup)?.removeAllViews()
            destroy()
        }
        webView = null
        super.onDestroy()
    }
}

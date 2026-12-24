# 保留 JS 交互桥接类与方法，防止 R8 混淆破坏网页调用 AndroidBridge.setDarkMode()
-keepattributes JavascriptInterface
-keepclassmembers class * {
    @android.webkit.JavascriptInterface <methods>;
}
-keep @androidx.annotation.Keep class * { *; }
-keepclassmembers class * {
    @androidx.annotation.Keep <methods>;
}
-keep class io.github.jacky088.autosave115.MainActivity$AndroidBridge { *; }

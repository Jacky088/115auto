plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// 签名策略：必须齐备全部 4 个 Secret 才使用正式密钥签名（升级可覆盖安装）；
// 任一缺失时回退调试签名（首次验证可用，正式发布前务必配齐 Secret）
val ksB64 = System.getenv("ANDROID_KEYSTORE_BASE64")
val ksPwd = System.getenv("ANDROID_KEYSTORE_PASSWORD")
val ksAlias = System.getenv("ANDROID_KEY_ALIAS")
val ksKeyPwd = System.getenv("ANDROID_KEY_PASSWORD")
val hasReleaseKeystore = !ksB64.isNullOrBlank() &&
    !ksPwd.isNullOrBlank() &&
    !ksAlias.isNullOrBlank() &&
    !ksKeyPwd.isNullOrBlank()

// 默认版本号与 Web 端保持一致：读取 web/package.json 的 version，避免手工维护导致滞后；
// CI 打标签发布时以 VERSION_NAME 环境变量为准，手动触发则自动沿用 web/package.json。
val webPackageJson = rootProject.file("../web/package.json")
val defaultVersionName = if (webPackageJson.exists()) {
    Regex("\"version\"\\s*:\\s*\"([^\"]+)\"")
        .find(webPackageJson.readText())
        ?.groupValues
        ?.get(1)
        ?: "3.1.0"
} else {
    "3.1.0"
}

val resolvedVersionName = System.getenv("VERSION_NAME")
    ?.trim()
    ?.removePrefix("v")
    ?.takeIf { it.isNotEmpty() }
    ?: defaultVersionName

// 从 SemVer 派生单调递增 versionCode（例：3.1.0 -> 30100），避免依赖 run_number 导致重建/fork 后倒退
fun computeVersionCode(ver: String): Int {
    val parts = Regex("""(\d+)\.(\d+)\.(\d+)""").find(ver)?.groupValues ?: return 1
    val major = parts[1].toIntOrNull() ?: 0
    val minor = (parts[2].toIntOrNull() ?: 0).coerceIn(0, 99)
    val patch = (parts[3].toIntOrNull() ?: 0).coerceIn(0, 99)
    return (major * 10000 + minor * 100 + patch).coerceAtLeast(1)
}

val resolvedVersionCode = System.getenv("VERSION_CODE")
    ?.trim()
    ?.toIntOrNull()
    ?.takeIf { it > 0 }
    ?: computeVersionCode(resolvedVersionName)

android {
    namespace = "io.github.jacky088.autosave115"
    compileSdk = 34

    defaultConfig {
        applicationId = "io.github.jacky088.autosave115"
        minSdk = 24
        targetSdk = 34
        versionCode = resolvedVersionCode
        versionName = resolvedVersionName
    }

    signingConfigs {
        if (hasReleaseKeystore) {
            create("ci") {
                storeFile = file("keystore.keystore") // CI 步骤已把 Secret 解码到此路径
                storePassword = ksPwd
                keyAlias = ksAlias
                keyPassword = ksKeyPwd
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            signingConfig = if (hasReleaseKeystore) signingConfigs.getByName("ci")
                            else signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    implementation("androidx.activity:activity-ktx:1.9.3")
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.swiperefreshlayout:swiperefreshlayout:1.1.0")
}

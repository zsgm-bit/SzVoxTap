import java.io.File
import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

// Release 签名（P0-2）：密钥不入库。按优先级读取
//   1) android/key.properties      （本地文件，已在 .gitignore）
//   2) VOXTAP_KEYSTORE / VOXTAP_STORE_PASSWORD / VOXTAP_KEY_ALIAS / VOXTAP_KEY_PASSWORD
//   3) android/app/release.keystore（默认本地路径，已在 .gitignore）
// 生成示例：
//   keytool -genkeypair -v -keystore android/app/release.keystore -alias voxtap ^
//     -keyalg RSA -keysize 2048 -validity 10000
val keystoreProperties = Properties().apply {
    val f = rootProject.file("key.properties")
    if (f.exists()) f.inputStream().use { load(it) }
}

fun resolveKeystore(path: String?): File? = path?.let {
    val f = if (File(it).isAbsolute) File(it) else rootProject.file(it)
    f.takeIf { file -> file.isFile }
}

val releaseStoreFile: File? = listOf(
    resolveKeystore(keystoreProperties.getProperty("storeFile")),
    resolveKeystore(System.getenv("VOXTAP_KEYSTORE")),
    resolveKeystore("app/release.keystore"),
).firstOrNull { it != null }

val releaseStorePassword: String = System.getenv("VOXTAP_STORE_PASSWORD")
    ?: keystoreProperties.getProperty("storePassword") ?: ""
val releaseKeyAlias: String = System.getenv("VOXTAP_KEY_ALIAS")
    ?: keystoreProperties.getProperty("keyAlias") ?: "voxtap"
val releaseKeyPassword: String = System.getenv("VOXTAP_KEY_PASSWORD")
    ?: keystoreProperties.getProperty("keyPassword") ?: releaseStorePassword

val checkReleaseSigning = tasks.register("checkReleaseSigning") {
    group = "verification"
    description = "确保 release 构建使用独立 keystore，绝不回退 debug 签名"
    doLast {
        if (releaseStoreFile == null || releaseStorePassword.isEmpty()) {
            throw org.gradle.api.GradleException(
                "release 签名未配置：请在 android/key.properties 配置 storeFile/storePassword/keyAlias/keyPassword，" +
                    "或设置 VOXTAP_KEYSTORE 等环境变量，或放置 android/app/release.keystore。已禁止使用 debug 签名。"
            )
        }
    }
}
tasks.matching { it.name == "assembleRelease" || it.name == "bundleRelease" }
    .configureEach { dependsOn(checkReleaseSigning) }

android {
    namespace = "com.szvoxtap.szvoxtap_app"
    // shared_preferences_android 要求 36；Flutter build 会自动下载缺失的 platform/build-tools
    compileSdk = 36
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        // TODO: Specify your own unique Application ID (https://developer.android.com/studio/build/application-id.html).
        applicationId = "com.szvoxtap.szvoxtap_app"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        // BluetoothHidDevice 需 28+，MediaCodec Opus 编码在 29+ 才比较普遍
        minSdk = 29
        targetSdk = flutter.targetSdkVersion
        // Uses the version code from pubspec.yaml. When using split APKs, 1000 * ABI_VERSION
        // is added automatically by Flutter. (https://developer.android.com/studio/build/configure-apk-splits#configure-APK-versions)
        // You can force using the value of versionCode by specifying the `-P force-version-code-ignoring-abi=true`
        // flag during build.
        //
        // Flutter Gradle Plugin 会把版本快照写进 android/android/local.properties（已 gitignore），
        // 本地增量构建时该文件可能残留升级前的旧值（实测卡在 0.6.0+2），导致打包出的 APK
        // versionName 停留在旧版、应用内更新判断永远认为有新版。这里直接以 pubspec.yaml 为准。
        val pubspec = file("../../pubspec.yaml")
        val pubspecVersion = if (pubspec.isFile) {
            pubspec.readLines()
                .firstOrNull { it.trim().startsWith("version:") }
                ?.substringAfter("version:")
                ?.trim()
                ?.takeIf { it.isNotEmpty() }
        } else {
            null
        }
        versionCode = pubspecVersion?.substringAfter('+')?.toIntOrNull() ?: flutter.versionCode
        versionName = pubspecVersion?.substringBefore('+') ?: flutter.versionName
    }

    signingConfigs {
        create("release") {
            if (releaseStoreFile != null) {
                storeFile = releaseStoreFile
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
            }
        }
    }
    buildTypes {
        release {
            // 没有独立 keystore 时 checkReleaseSigning 会让构建失败，不再静默用 debug 签名
            signingConfig = signingConfigs.getByName("release")
            // R8 会删除 ML Kit 组件注册器的无参构造导致扫码相机不可用，见 proguard-rules.pro
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}

dependencies {
    // FileProvider：把更新 APK 授权给系统安装器读取
    implementation("androidx.core:core:1.13.1")
}

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
    id("com.google.devtools.ksp")
    id("com.chaquo.python")
}

val registeredQqAppId = providers.gradleProperty("qqAppId").orElse("").get()
// 新版引用了官方仓库缺失的 Polaris，四个组件统一使用可获取的官方稳定版本。
val douyinSdkVersion = "0.2.0.10"

android {
    namespace = "com.nekopet.app"
    compileSdk = 35
    defaultConfig {
        applicationId = "com.nekopet.app"
        minSdk = 26
        targetSdk = 35
        versionCode = 37
        versionName = "0.8.3"
        ndk {
            abiFilters += providers.gradleProperty("nekoAbis")
                .orElse("arm64-v8a").get().split(',')
        }
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String", "QQ_APP_ID", "\"" + registeredQqAppId + "\"")
        manifestPlaceholders["qqScheme"] = if (registeredQqAppId.isBlank()) "nekopet-qq-unconfigured" else "tencent" + registeredQqAppId
    }
    signingConfigs.getByName("debug") {
        storeFile = rootProject.file("../.codex/android-tools/keys/debug.keystore")
        storePassword = "android"
        keyAlias = "androiddebugkey"
        keyPassword = "android"
    }
    buildTypes {
        debug { signingConfig = signingConfigs.getByName("debug") }
        release { isMinifyEnabled = false }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { compose = true; buildConfig = true }
    testOptions { unitTests.isIncludeAndroidResources = true }
    androidResources { noCompress += listOf("zip", "bin") }
    packaging {
        jniLibs.useLegacyPackaging = true
        resources.excludes += setOf("META-INF/AL2.0", "META-INF/LGPL2.1", "META-INF/LICENSE*", "META-INF/NOTICE*")
        resources.merges += "META-INF/DEPENDENCIES"
    }
}
ksp { arg("room.schemaLocation", file("schemas").path) }

chaquopy {
    defaultConfig {
        version = "3.11"
        buildPython(providers.gradleProperty("nekoBuildPython")
            .orElse(rootProject.file("../.codex/.venv/Scripts/python.exe").absolutePath).get())
        pip {
            install("-r", file("requirements-android.txt").absolutePath)
            install(rootProject.file("../neko/deps/pyncm_async-1.8.1-py3-none-any.whl").absolutePath)
            options("--find-links", rootProject.file("../.codex/neko-migration/dependencies/wheels").absolutePath)
        }
    }
}

// 本地原生制品更新时重新安装依赖，避免只比较 find-links 路径而继续打入旧轮子。
tasks.matching { it.name.startsWith("install") && it.name.endsWith("PythonRequirements") }.configureEach {
    inputs.files(rootProject.fileTree("../.codex/neko-migration/dependencies/wheels") {
        include("*.whl")
    }).withPropertyName("nekoNativeWheels").withPathSensitivity(PathSensitivity.RELATIVE)
}

// 完整原版源码和角色资源随 APK 分发，用户记忆始终写入独立的数据目录。
val nekoAssets = layout.buildDirectory.dir("generated/nekoAssets")
val packageNekoRuntime by tasks.registering(Zip::class) {
    doFirst {
        // 上游前端构建会解包内置角色并产出实际页面；源码本身不能替代这些运行资源。
        val requiredFrontendFiles = listOf(
            "static/yui-lolita/yui-lolita.model3.json",
            "static/yui-origin/yui-origin.model3.json",
            "static/pngtuber/yui-lolita/model.json",
            "static/pngtuber/yui-origin/model.json",
            "static/pngtuber/yui-sister/model.json",
            "frontend/plugin-manager/dist/index.html",
            "static/react/neko-chat/neko-chat-window.iife.js",
            "static/react/neko-chat/neko-chat-window.css",
        )
        val missing = requiredFrontendFiles.filter {
            val asset = rootProject.file("../neko/$it")
            !asset.isFile || asset.length() == 0L
        }
        check(missing.isEmpty()) {
            "原版前端资源尚未构建，请在 neko 的实际目录执行 build_frontend.bat 或 build_frontend.sh：${missing.joinToString()}"
        }
    }
    from(rootProject.file("../neko")) {
        include("app/**", "brain/**", "config/**", "knowledge/**", "launcher_core/**")
        include("local_server/**", "main_logic/**", "main_routers/**", "memory/**")
        include("plugin/**", "services/**", "steamworks/**", "utils/**", "theater_workshop/**")
        include("assets/**", "static/**", "templates/**", "frontend/**", "deps/**")
        include("data/tiktoken_cache/**")
        include("data/embedding_models/local-text-retrieval-v1/**")
        include("LICENSE", "NOTICE", "pyproject.toml", "uv.lock")
        exclude("**/__pycache__/**", "**/.pytest_cache/**", "**/node_modules/**")
        exclude("**/.git/**", "**/.venv/**", "**/.codex/**", "**/*.pyc")
        // 旧原生微信仅保留工作区中的历史研究资料，不进入新的运行资源。
        exclude("app/android_wechat.py", "app/android_wechat_login.py", "app/android_wechat_transport.py", "app/android_wechat_video.py", "app/android_wechat_memory.py")
        exclude("plugin/plugins/qq_android/**", "plugin/plugins/wechat_android/**")
    }
    archiveFileName.set("neko-runtime.zip")
    destinationDirectory.set(nekoAssets)
    isPreserveFileTimestamps = false
    isReproducibleFileOrder = true
}
android.sourceSets.getByName("main").assets.srcDir(nekoAssets)
// Zip 的目标目录不是 OutputDirectory；在所有 Android 构建前明确生成原版资源。
tasks.matching { it.name == "preBuild" }.configureEach {
    dependsOn(packageNekoRuntime)
}

tasks.withType<Test>().configureEach {
    // 与标准依赖仓库保持一致，避免测试运行时从不可用的默认节点下载 Android 镜像。
    systemProperty("robolectric.dependency.repo.url", "https://maven.aliyun.com/repository/public")
}

dependencies {
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.25.0")
    val composeBom = platform("androidx.compose:compose-bom:2025.04.01")
    implementation(composeBom)
    androidTestImplementation(composeBom)
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.webkit:webkit:1.12.1")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.9.0")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.9.0")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    debugImplementation("androidx.compose.ui:ui-tooling")
    implementation("androidx.room:room-runtime:2.7.2")
    implementation("androidx.room:room-ktx:2.7.2")
    ksp("androidx.room:room-compiler:2.7.2")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.squareup.retrofit2:retrofit:2.11.0")
    implementation("com.squareup.retrofit2:converter-kotlinx-serialization:2.11.0")
    implementation("com.google.zxing:core:3.5.3")
    implementation("org.commonmark:commonmark:0.21.0")
    implementation(files("libs/open_sdk_3.5.19_r9483ffc7_lite.jar"))
    implementation("com.tencent.mm.opensdk:wechat-sdk-android:6.8.40")
    implementation("com.bytedance.ies.ugc.aweme:opensdk-china-external:$douyinSdkVersion")
    implementation("com.bytedance.ies.ugc.aweme:opensdk-common:$douyinSdkVersion")
    implementation("com.bytedance.ies.ugc.aweme:openokhttp-china-external:$douyinSdkVersion")
    implementation("com.bytedance.ies.ugc.aweme:openpicasso-china-external:$douyinSdkVersion")
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.microsoft.onnxruntime:onnxruntime:1.25.0")
    testImplementation("org.robolectric:robolectric:4.14.1")
    testImplementation("androidx.test:core:1.6.1")
    testImplementation("androidx.room:room-testing:2.7.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.10.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation(composeBom)
    testImplementation("androidx.compose.ui:ui-test-junit4")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}

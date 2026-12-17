plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.tationx.xcut"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.tationx.xcut"
        minSdk = 24
        targetSdk = 34
        versionCode = 1002
        versionName = "1.0.2"
    }

    signingConfigs {
        create("release") {
            val ksPath = System.getenv("XCUT_KEYSTORE_PATH")
            if (!ksPath.isNullOrBlank() && file(ksPath).exists()) {
                storeFile = file(ksPath)
                storePassword = System.getenv("XCUT_KEYSTORE_PASS") ?: "xcutrelease"
                keyAlias = System.getenv("XCUT_KEY_ALIAS") ?: "xcut"
                keyPassword = System.getenv("XCUT_KEY_PASS") ?: "xcutrelease"
                enableV1Signing = true
                enableV2Signing = true
                enableV3Signing = true
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            val ksPath = System.getenv("XCUT_KEYSTORE_PATH")
            if (!ksPath.isNullOrBlank() && file(ksPath).exists()) {
                signingConfig = signingConfigs.getByName("release")
            }
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    packaging {
        jniLibs {
            useLegacyPackaging = false
        }
    }
}

val syncXCutWebAssets by tasks.registering {
    val rootRepoDir = rootProject.projectDir.parentFile
    val uiSrc = file("$rootRepoDir/xcut_ui.html")
    val logoSrc = file("$rootRepoDir/xcut_logo.png")
    val assetsOut = file("src/main/assets")
    val iconOut = file("src/main/res/drawable-nodpi")
    inputs.files(uiSrc, logoSrc)
    outputs.dir(assetsOut)
    outputs.dir(iconOut)
    doLast {
        assetsOut.mkdirs()
        iconOut.mkdirs()
        val oldDrawable = file("src/main/res/drawable/ic_xcut_logo.png")
        if (oldDrawable.exists()) oldDrawable.delete()
        if (uiSrc.exists()) uiSrc.copyTo(file("$assetsOut/xcut_ui.html"), overwrite = true)
        if (logoSrc.exists()) {
            logoSrc.copyTo(file("$assetsOut/logo.png"), overwrite = true)
            logoSrc.copyTo(file("$iconOut/ic_xcut_logo.png"), overwrite = true)
        }
    }
}

tasks.named("preBuild").configure {
    dependsOn(syncXCutWebAssets)
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.activity:activity-ktx:1.9.3")
    implementation("androidx.webkit:webkit:1.12.1")
    implementation("dev.ffmpegkit-maintained:ffmpeg-kit-full:8.1.9")
}

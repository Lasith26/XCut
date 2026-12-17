plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.tationx.xcut"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.tationx.xcut"
        minSdk = 24
        targetSdk = 35
        versionCode = 1002
        versionName = "1.0.2"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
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
            useLegacyPackaging = true
        }
    }
}

val syncXCutWebAssets by tasks.registering {
    val rootRepoDir = rootProject.projectDir.parentFile
    val uiSrc = file("$rootRepoDir/xcut_ui.html")
    val logoSrc = file("$rootRepoDir/xcut_logo.png")
    val assetsOut = file("src/main/assets")
    val iconOut = file("src/main/res/drawable")
    inputs.files(uiSrc, logoSrc)
    outputs.dir(assetsOut)
    outputs.dir(iconOut)
    doLast {
        assetsOut.mkdirs()
        iconOut.mkdirs()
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

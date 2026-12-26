plugins {
    id("com.android.application") version "8.7.3"
    id("org.jetbrains.kotlin.android") version "2.1.0"
}
android {
    namespace = "com.example.simple"
    compileSdk = 35
    defaultConfig {
        applicationId = "com.example.simple"
        minSdk = 26
        targetSdk = 35
    }
}

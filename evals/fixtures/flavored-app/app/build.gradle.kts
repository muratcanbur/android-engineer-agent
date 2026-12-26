plugins {
    id("com.android.application")
}
android {
    namespace = "com.example.flavored"
    compileSdk = 35
    flavorDimensions += "tier"
    productFlavors {
        create("free") { dimension = "tier" }
        create("pro") { dimension = "tier" }
    }
}

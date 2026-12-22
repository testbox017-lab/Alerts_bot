pluginManagement {
    repositories {
        google()
        // зеркало Maven Central у Google: сам Central отвечает раннерам GitHub 429, и сборка падает
        maven("https://maven-central.storage-download.googleapis.com/maven2")
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        maven("https://maven-central.storage-download.googleapis.com/maven2")
        mavenCentral()
    }
}
rootProject.name = "AlertsSvitlo"
include(":app")

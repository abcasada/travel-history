// The Android companion (docs/design/android-desktop.md §19.1, D-310). Two modules:
// :core is plain Kotlin/JVM (pairing links, the upload API client, the resumable uploader, the
// queue): every rule that can be tested without a device lives there. :app is the Android shell.
pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        mavenCentral()
    }
}

dependencyResolutionManagement {
    repositoriesMode = RepositoriesMode.FAIL_ON_PROJECT_REPOS
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        mavenCentral()
    }
}

rootProject.name = "travel-companion"
include(":core", ":app")

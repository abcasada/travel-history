# Android companion: build, sign, install

The companion app (`android/`; design [android-desktop.md](design/android-desktop.md) §19.1,
patterns [android-patterns.md](design/android-patterns.md), D-310) is built in a container like
everything else. Nothing is installed on the host.

## Build and test

```
./dev android build      # debug APK: android/app/build/outputs/apk/debug/app-debug.apk
./dev android test       # JVM unit tests of :core and :app
```

The first run builds the image `travel-history-android:<hash>` (Temurin JDK 21, Android SDK
command-line tools, platform 37.2, build-tools 37.0.0, Gradle 9.9.2; every download checked by
SHA-256, the base pinned by digest) and downloads the Gradle dependencies into `var/android/`
(about 1 GB, per checkout, git-ignored). Later runs reuse both. Each run prints its time and the
container's peak memory.

Memory: the container is capped at 2560 MiB without swap (`ANDROID_BUILD_MEMORY` changes it); the
Gradle JVM gets a 1280 MiB heap, one worker, Kotlin compiled in-process, and no daemon stays
behind. Measured figures are in [resource-budget.md](design/resource-budget.md) §21.11. Check
`free -m` first when a lane is running tests beside it: keep 2 GiB available.

Other commands: `./dev android gradle <tasks>` runs any Gradle task, `./dev android clean`
deletes the build outputs, `./dev android image` builds only the image, and
`./dev android verify-deps` rewrites `android/gradle/verification-metadata.xml` after a
dependency change (Gradle then refuses any download whose SHA-256 differs).

## Install the debug build

The debug APK is signed with this checkout's own debug key
(`var/android/user/.android/debug.keystore`, made by the Android tools on the first build). Its
application id is `com.adamcasada.travel.debug`, so it installs beside a release build. Copy the
APK to the phone and open it (allow installing from that app when Android asks), or with USB
debugging on: `adb install -r app-debug.apk` from a machine that has `adb`.

A debug build may pair with the dev stack over plain HTTP on the LAN or VPN
(`http://<lan-host>:8780`; private addresses and LAN names only). Release builds pair only
with HTTPS servers.

## Pair it

On the web app, open **Upload devices** (account menu, or the Me tab on a phone), add the phone,
then in the app tap **Scan the pairing code**, or paste the pairing link. Opening the link on
the phone itself works too. The app shows the server's name and asks before it stores anything.
The token is sealed with a key in the phone's Keystore; **Unpair** deletes both.
[companion-upload.md](companion-upload.md) has the server side.

## Release signing (Adam's step)

A release APK must be signed with a key that only Adam holds: every update has to be signed
with the same key, and anyone with it could ship an "update". The key never goes into git or
into the repository directory.

1. Make the key once, in a container (nothing installed on the host). Choose a strong password
   and keep it in your password manager.

   ```
   mkdir -p ~/apps/travel-history-prod/android-signing && chmod 700 ~/apps/travel-history-prod/android-signing
   docker run --rm -it --user "$(id -u):$(id -g)" \
     -v ~/apps/travel-history-prod/android-signing:/k -w /k \
     eclipse-temurin:21.0.13_9-jdk-noble@sha256:bc12ebd88ffa6dda0092940e179365b05aef8d813b867f9df5a1f168c9a44feb \
     keytool -genkeypair -keystore release.jks -alias travel -keyalg RSA -keysize 4096 \
       -validity 10000 -dname "CN=Travel companion"
   ```

2. Next to it, `signing.properties` (mode 0600):

   ```
   storePassword=<the keystore password>
   keyAlias=travel
   keyPassword=<the key password>
   ```

3. Back up `release.jks` and the passwords somewhere other than this server (losing them means
   the app can't be updated in place; people would uninstall and pair again).
4. `./dev android release` builds `android/app/build/outputs/apk/release/app-release.apk`,
   minified, signed with that key (it mounts the directory read-only; `ANDROID_SIGNING_DIR`
   points elsewhere).

Publishing to any app store needs Adam's approval and accounts (CLAUDE.md); sideloading the APK
needs neither.

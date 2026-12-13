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

## Share photos to a trip

With the phone paired, open a photo (or select several) in the gallery or any app, choose
**Share**, then **Travel**. The app copies the photos into its own private storage at once, so
you can leave the gallery. Then:

1. Choose the trip from the list: the trips you can add photos to, the ones in progress first,
   then the nearest to today, with their dates. The last trip you used is chosen for you when
   it's listed, else a trip in progress. For a trip not in the list, tap **Another trip: type
   its number** and type the number at the end of the trip page's address (`.../app/trips/12`)
   or paste the address. A phone paired before the list existed gets the number field with a
   note: add the device again on Upload devices and pair with the new code to get the list
   (D-390).
2. Tap **Add to the trip**. The first time, Android asks whether Travel may send notifications;
   the photos upload either way.

The photos go in the background: you can close the app. The paired screen lists each one (waiting,
sending, added, or why it failed) with **Retry** and **Remove**. When a batch is finished
there is one notification per trip ("3 photos added to “Lakes”", or "trip 12" for a typed number); tapping it opens the trip in
the browser. If the server stops accepting this phone (the token was revoked on Upload devices),
uploads pause with a notification; pair again and the waiting photos start over.

## Upload a Timeline export

If the device was added with **Also allow Timeline uploads** ticked on Upload devices (off by
default: it writes to your whole location history; D-430), the paired screen has a **Timeline
export** section. Export the Timeline on the phone first ([timeline-export.md](timeline-export.md):
Settings → Location → Location services → Timeline → Export Timeline data), then tap **Upload a
Timeline export** and pick the file in the system file picker. Travel reads only the file you
pick: it copies it into its private storage (checking that it is JSON and within the server's
limit), queues it with the photos, and sends it the same way, resumable, in the background. The
list shows its progress, and one notification says whether it was imported ("Timeline export
imported", or "already imported" when the server had this exact file); tapping it opens the
Imports page in the browser, which shows what it added and any trips flagged for review. The
server names the file `Timeline.json`, never the picked file's own name. A phone paired without
Timeline uploads shows a sentence instead: add the device again with them allowed.

How it runs: Android 14 and later uses a user-initiated data transfer job (its notification shows
progress, and you can stop it from the phone's task manager); Android 8 to 13 uses expedited background work with a
foreground notification. Waits after a poor connection or a rate limit are scheduled for when the
phone has a connection again. A failed photo keeps its copy on the phone until you remove it.

## Check it on a real phone (Adam's step)

The JVM tests cover the logic; these steps cover what only a phone can show. Use the debug
build against the dev stack over the LAN or VPN (`http://<lan-host>:8780`), or the release build
over HTTPS after go-live. Write down anything that differs.

1. **Install and pair.** Install the debug APK. On the web app, open Upload devices, add the phone,
   scan the code (or paste the link). The app should say it was paired and "The server accepts this
   phone".
2. **One photo.** In the gallery, share one photo to Travel, pick a trip from the list (check it
   lists your trips with the right dates, a trip in progress first), tap Add. The notification shows progress; the list shows Added; within a minute the photo is
   on the trip's page (`/app/trips/<id>`), without its location. The result notification opens
   that page.
3. **Several photos, screen off.** Share five photos, add them, turn the screen off for a couple of
   minutes. They should all arrive.
4. **No connection.** Share a photo with the phone in aeroplane mode. It should wait ("will try again
   soon"); turn aeroplane mode off and it should go on by itself.
5. **A wrong trip.** Tap "Another trip: type its number", add a photo to a trip number that
   doesn't exist: the row should say the trip wasn't found, with Retry and Remove. Remove it.
6. **Revoke.** On Upload devices, revoke the phone while a photo is waiting (aeroplane mode on),
   then turn the connection back on. Uploads should pause with a "pair again" notification. Pair
   again with a new link: the waiting photo should go through.
7. **Notification permission.** On Android 13 or later, the first Add asks for it. Say no once:
   uploads still run, only the notifications are missing.
8. **Timeline export.** Add the phone again on Upload devices with "Also allow Timeline uploads"
   ticked and pair with the new code: the paired screen shows **Upload a Timeline export**. Export
   the Timeline on the phone, pick the file: the list shows it sending, then "Imported into your
   location history", and the notification opens the Imports page, where the import is listed.
   Pick the same file again: it should say "already imported". A phone paired without the box
   ticked shows the sentence about adding it again, and no button.
9. **Stop it.** On Android 14 or later, during a big upload open the phone's task manager (the
   active apps list in the notification shade) and stop Travel; the upload should stop and pick up
   where it left off when you open the app again (the server keeps a partial upload for a day).

## Building from an empty cache

`./dev android build` and `./dev android test` work from an empty Gradle cache (the proof run for
dependency checksums, and the measured figures in [resource-budget.md](design/resource-budget.md)
§21.11): `ANDROID_CACHE_DIR=$PWD/var/android-empty ./dev android build`. The directory must be on
disk, not tmpfs.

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

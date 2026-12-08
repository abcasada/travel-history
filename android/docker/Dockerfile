# Build image for the Android companion (D-310): JDK, Android SDK command-line tools, the one
# platform and build-tools version the app compiles against, and Gradle. Everything pinned:
# the base by digest (D-78: at least 14 days old), every download by SHA-256. Runs as the
# caller's uid (`./dev android …`, scripts/android.sh); nothing here needs root at run time.
# Every binary must run without AVX (the host is a Xeon W3565): HotSpot picks its CPU features
# at start-up, and aapt2 (from Google's Maven, in the Gradle cache) is checked by the build.
FROM eclipse-temurin:21.0.13_9-jdk-noble@sha256:bc12ebd88ffa6dda0092940e179365b05aef8d813b867f9df5a1f168c9a44feb

# Android SDK command-line tools 23.0 (2026-08-19). SHA-1 as published in Google's
# repository2-3.xml; the SHA-256 was computed from the same file.
ARG CMDLINE_TOOLS_ZIP=commandlinetools-linux-16111833_latest.zip
ARG CMDLINE_TOOLS_SHA256=0877a1d048fe4a24efe2eff536ca4223f7adeb58648bb81909d33c446918cfa8
# Gradle 9.9.2 (2026-11-19); checksum from services.gradle.org.
ARG GRADLE_VERSION=9.9.2
ARG GRADLE_SHA256=971fcd7150ca4ba04852c0b2ca0d2d0ab9468e14b03473eab19528809914c76b
# The SDK packages the app needs (android/app/build.gradle.kts: compileSdk, buildToolsVersion).
# sdkmanager checks each archive against the checksum in Google's repository index.
ARG SDK_PACKAGES="platforms;android-37.2 build-tools;37.0.0 platform-tools"

ENV ANDROID_HOME=/opt/android-sdk \
    GRADLE_HOME=/opt/gradle \
    LANG=C.UTF-8
ENV PATH=$GRADLE_HOME/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$PATH

RUN apt-get update \
 && apt-get install -y --no-install-recommends unzip curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

RUN set -eu; cd /tmp \
 && curl -fsSL -A build-client -o tools.zip "https://dl.google.com/android/repository/$CMDLINE_TOOLS_ZIP" \
 && echo "$CMDLINE_TOOLS_SHA256  tools.zip" | sha256sum -c - \
 && mkdir -p "$ANDROID_HOME/cmdline-tools" \
 && unzip -q tools.zip -d "$ANDROID_HOME/cmdline-tools" \
 && mv "$ANDROID_HOME/cmdline-tools/cmdline-tools" "$ANDROID_HOME/cmdline-tools/latest" \
 && rm tools.zip \
 && curl -fsSL -A build-client -o gradle.zip "https://services.gradle.org/distributions/gradle-$GRADLE_VERSION-bin.zip" \
 && echo "$GRADLE_SHA256  gradle.zip" | sha256sum -c - \
 && unzip -q gradle.zip -d /opt \
 && mv "/opt/gradle-$GRADLE_VERSION" "$GRADLE_HOME" \
 && rm gradle.zip

# Accepting the Android SDK licence is a condition of using the SDK at all (D-310).
RUN set -eu; yes | sdkmanager --licenses >/dev/null \
 && sdkmanager --install $SDK_PACKAGES >/dev/null \
 && rm -rf /root/.android /tmp/* \
 && chmod -R a+rX "$ANDROID_HOME"

# Gradle and the Android tools write only to the mounted cache (GRADLE_USER_HOME,
# ANDROID_USER_HOME) and the project's build directories.
WORKDIR /src

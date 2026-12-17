# Mobile release roadmap: Android and Google Play, alongside iOS

- **Status:** Proposed
- **Date:** 2026-11-24
- **Builds on:** [ADR 0003](../adr/0003-ios-app-shell.md) (the Expo shell around the live web app)

## Summary

The Expo shell in `mobile/` is already cross-platform: Expo, `react-native-webview`, `expo-local-authentication` and `expo-haptics` all run on Android. Android is therefore a second target for the same shell, not a second app. Most of the work is Android behaviour the iPhone never needed (the back button, edge-to-edge insets, file pickers and downloads) and the Play Console paperwork.

Android also unblocks things iOS is waiting on. A Google Play account costs a one-time $25 (Apple charges $99 a year). An Android development build can be installed from an APK with no paid account at all. That means push notifications, App Links and the review-account flow can be built and tested on Android first, and iOS reuses them once the Apple account exists.

**The long pole is Google's testing rule, not the code.** A new personal developer account has to run a closed test with at least 12 testers who stay opted in for 14 days in a row before it can apply for production. Start that clock as soon as a build is usable.

## Where things stand

| | iOS | Android |
|---|---|---|
| Shell runs in Expo Go | Yes | Should work, untested |
| Face ID / fingerprint lock | Yes | Same module, untested |
| Haptics, share sheet, offline screen | Yes | Same modules, untested |
| Sign-in from the app (device code, #294) | Yes | Same flow, untested |
| Back button | n/a | **Missing** |
| Edge-to-edge insets | Safe-area handled | **Needs checking** |
| Push, deep links | Wait for an Apple account | Possible now with a dev build |
| Store account | None | None |

## Phases

### Phase 0: run it on an Android phone (free, about a day)

1. Run the shell in Expo Go on an Android phone or emulator and record what breaks.
2. The shell injects `platform: 'android'` instead of a hard-coded `'ios'`. `web/src/native.ts` already falls back to `ReactNativeWebView`, so the page still detects the app either way; this makes the platform explicit for styling.
3. Rename ADR 0003 and `mobile/README.md` from "iOS app" to "mobile app", and fix the README's stale note that sign-in from the app is not built.

### Phase 1: Android parity in the shell

1. **Back button.** The hardware or gesture back closes the open sheet, dialog or chat first, then goes back in WebView history, then leaves the app. This needs a new bridge message (`back`) that the page answers with whether it handled it. The page already has a single overlay component (#300), so there is one place to hook it.
2. **Edge-to-edge.** Android 15 and later draw behind the system bars, and Android WebView does not reliably fill CSS `env(safe-area-inset-*)`. The shell passes the insets to the page as CSS variables, and the page uses them where it uses `env()` today.
3. **Keyboard.** The chat composer and forms stay above the keyboard (`softwareKeyboardLayoutMode: "resize"`).
4. **Receipt photos and statement import.** File inputs and camera capture work inside the WebView, with the camera permission requested only when it is used.
5. **CSV export.** Android WebView does not handle downloads by itself. The page sends the file through the bridge, and the shell saves or shares it.
6. **Biometric lock.** Fingerprint or face, with the device PIN as fallback, and the same 60-second rule as iOS.
7. **Dark mode and the status bar**, matched to the Paper ground colours.

### Phase 2: a real build, still free

1. Pick the permanent application ID. `com.benjaminwo.nexus` is a placeholder, and **an Android package name can never change after the first Play upload.** Use the same ID as iOS.
2. EAS Build (free tier) produces an Android development build and an internal APK. Signing uses Play App Signing, with the upload key held by EAS.
3. **Push notifications** through Expo push with FCM (a free Firebase project). The server already has notification levels, quiet hours and a daily cap; the app registers its token and the server adds the app as a channel next to Telegram.
4. **App Links.** Publish `/.well-known/assetlinks.json` on nexus-prime.app so links to the site open in the app.
5. **A review account.** Both stores need to sign in to review the app, and sign-in today needs Telegram and an invite. Add a reviewer login with seeded demo data, disabled by default and switched on only during a review. This touches auth, so it is a separate sensitive PR with its own spec.

### Phase 3: Play Console and the closed test

1. Create the Google Play developer account ($25, identity check). On a personal account the developer's legal name is shown on the listing.
2. Fill in the required declarations:
   - **Data safety:** what is collected (financial records, chat messages, receipt photos, email receipts if connected) and that it is encrypted in transit and can be deleted.
   - **Financial features:** personal finance tracking only; no loans, payments or trading.
   - **App access:** the reviewer login from Phase 2.
   - **Account deletion:** in the app and on a public web page. Check that "Delete everything" removes the account, not just the data.
   - **Content rating, target audience (adults), privacy policy** (already at nexus-prime.app).
3. Store listing: icon, feature graphic and phone screenshots in the Paper style, with copy that presents Nexus as the assistant suite rather than a finance tracker.
4. **Closed test:** at least 12 testers opted in for 14 continuous days. Keep a short log of fixes from tester feedback, because the production application asks about it.

### Phase 4: Play production

1. Apply for production access with the closed-test results.
2. Staged rollout: 20%, then 50%, then 100%, watching crashes and ANRs in Play Console.
3. Release flow: web changes reach the app without a store release. A new store build is needed only when the shell changes (new native feature, Expo SDK upgrade, target API bump). Use EAS Update for JS-only shell fixes.

### iOS, in parallel once the Apple account exists

The ADR 0003 path is unchanged: Apple Developer account, then TestFlight, then App Store review. It reuses the review account, push service and deep-link work from Phase 2. Two review risks to settle before submitting:

- **Guideline 4.2 (minimum functionality):** covered by the native features, plus push, before submission (ADR 0003).
- **Guideline 4.8 (login services):** an app whose only sign-in is a third-party service may need to offer an alternative such as Sign in with Apple. Check whether Telegram sign-in triggers this before submitting.

## Store requirements to re-check before each submission

These change every year, so check the console rather than this page:

- Play's minimum target API level. New apps must target a recent Android version, and Expo SDK upgrades usually cover it.
- Play's testing rule for new personal accounts (12 testers for 14 days at the time of writing).
- Apple's review guidelines 4.2, 4.8 and 5.1.1(v) (account deletion).

## Costs

| Item | Cost |
|---|---|
| Google Play developer account | $25 once |
| Apple Developer Program | $99 a year |
| EAS Build / Update | Free tier is enough at this scale |
| Firebase (FCM) | Free |

## Open questions for the owner

1. Ship Android first? It is cheaper, push can be built now, and the 14-day test can run while iOS waits for an Apple account.
2. Who are the 12 closed testers? Friends from the Telegram invite list are the obvious pool.
3. What is the final application ID? It is permanent on Play.
4. Personal or organisation developer account? An organisation account needs a D-U-N-S number but shows the company name instead of yours.

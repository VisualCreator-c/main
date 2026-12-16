# Combined Stage 6.2 + Stage 5.2 Subscription UI

This build keeps Stage 6.2 as the application baseline and incorporates the more complete Stage 5.2
subscription implementation. The subscription feature has been integrated into the current two-chat UI
rather than restoring the older Stage 5.2 placeholder chat or its four-page navigation.

## Final navigation order

1. Jarvis home
2. Jarvis command chat
3. Local AI chat
4. Settings
5. Subscription

The sidebar upgrade card opens page 5. `assistant_action(navigate, subscription)` and the alias `plans`
route to the same page. The subscription page is included in the main stack and follows the existing
localization and panel-opacity behavior.

## Shared entitlement lifecycle

`app.py::_build_licensing()` is the only production construction point for `LicenseManager` and
`EntitlementService`. The resulting service is injected into `MainWindow` and passed into `_attach_voice`.
`SubscriptionPage` updates the visible tier after successful activation/deactivation; `MainWindow` forwards
the tier to `ChatPage.set_tier()`, which updates `LocalModelManager`. `JarvisCore` uses the same entitlement
gate. A licensing startup failure fails closed to an isolated FREE preview service.

## Merged Stage 5.2 variants

The 713-test Stage 5.2 implementation (`subscription.features`, `subscription.presenter` and the newer
`SubscriptionService`) is authoritative. The second Stage 5.2 archive's `SUBSCRIPTION_UI.md` was merged
and its `feature_info` interface is retained as a derived compatibility adapter, avoiding two independent
feature metadata registries. The safe FREE startup fallback from the second variant is retained.

## Validation caveats

The combined suite is run from a clean extraction. PySide6 rendering is not claimed unless the real Qt-only
tests run on a system with PySide6. Windows APIs, real llama.cpp downloads, model inference, and shutdown
or restart are not executed by this merge validation.

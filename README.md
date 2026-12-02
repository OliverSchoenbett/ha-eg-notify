# ha-eg-notify

Home Assistant app repository with one app, **EG Notifications**: a small web push service that lets housemates subscribe their phones to events from Home Assistant without having a Home Assistant account.

## How it works

- Serves a password-protected subscribe page on port 8080 (put a reverse proxy with TLS in front, e.g. Nginx Proxy Manager → `local-eg-notify:8080`).
- Visitors log in once (cookie lasts a year), pick topics and allow notifications. The browser's push subscription is stored in `/data`.
- The app listens on the Home Assistant MQTT broker (credentials come from the Supervisor, `mqtt:need`). A message on `notify/eg/<topic>` is pushed to every device subscribed to `<topic>`.
- VAPID keys are generated on first start and kept in `/data`.

## Sending a notification from Home Assistant

```yaml
action: mqtt.publish
data:
  topic: notify/eg/waschmaschine
  payload: '{"title": "Waschmaschine", "body": "Die Wäsche ist fertig."}'
```

Retained messages are ignored. Topics are defined in `eg_notify/app/server.py` (`TOPICS`).

## Install

Settings → Apps → App store → ⋮ → Repositories → add this repository's URL, then install **EG Notifications**, set a password in its configuration and start it.

iPhone users must add the page to their home screen before Safari allows push notifications.

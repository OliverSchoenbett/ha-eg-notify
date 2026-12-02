"""EG Notifications: web push subscriptions for the ground-floor flat, fed by MQTT."""
import asyncio, base64, hashlib, hmac, json, logging, os, secrets, threading, time

from aiohttp import web, ClientSession
import paho.mqtt.client as mqtt
from py_vapid import Vapid02, b64urlencode
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pywebpush import webpush, WebPushException

DATA = os.environ.get("DATA_DIR", "/data")
STATIC = os.path.join(os.path.dirname(__file__), "static")
SUBS_FILE = os.path.join(DATA, "subscriptions.json")
KEY_FILE = os.path.join(DATA, "vapid.pem")
SECRET_FILE = os.path.join(DATA, "secret")
TOPIC_PREFIX = "notify/eg/"
TOPICS = [
    {"id": "waschmaschine", "name": "Waschmaschine fertig", "desc": "Sobald eine Wäsche durch ist."},
    {"id": "gruenstrom", "name": "Grünstrom-Tipp", "desc": "Morgens: wann der Strom heute am saubersten ist."},
]
COOKIE = "egn"
COOKIE_AGE = 365 * 24 * 3600

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("eg_notify")


def load_options():
    try:
        with open(os.path.join(DATA, "options.json")) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"password": os.environ.get("EG_PASSWORD", "")}


def load_secret():
    if not os.path.exists(SECRET_FILE):
        with open(SECRET_FILE, "w") as f:
            f.write(secrets.token_hex(32))
    with open(SECRET_FILE) as f:
        return f.read().strip().encode()


def load_vapid():
    if not os.path.exists(KEY_FILE):
        v = Vapid02()
        v.generate_keys()
        v.save_key(KEY_FILE)
        log.info("Generated new VAPID key")
    v = Vapid02.from_file(KEY_FILE)
    raw = v.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return v, b64urlencode(raw)


class Store:
    def __init__(self):
        self.lock = threading.Lock()
        try:
            with open(SUBS_FILE) as f:
                self.subs = json.load(f)
        except (FileNotFoundError, ValueError):
            self.subs = {}

    def save(self):
        tmp = SUBS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.subs, f)
        os.replace(tmp, SUBS_FILE)

    def put(self, sub, topics):
        with self.lock:
            self.subs[sub["endpoint"]] = {"sub": sub, "topics": topics, "since": int(time.time())}
            self.save()

    def drop(self, endpoint):
        with self.lock:
            if self.subs.pop(endpoint, None) is not None:
                self.save()

    def for_topic(self, topic):
        with self.lock:
            return [v["sub"] for v in self.subs.values() if topic in v["topics"]]


OPTIONS = load_options()
PASSWORD = OPTIONS.get("password", "")
SECRET = load_secret()
VAPID, VAPID_PUBLIC = load_vapid()
STORE = Store()


def sign(value):
    mac = hmac.new(SECRET, value.encode(), hashlib.sha256).hexdigest()
    return value + "." + mac


def authed(request):
    tok = request.cookies.get(COOKIE, "")
    value, _, mac = tok.rpartition(".")
    return bool(value) and hmac.compare_digest(sign(value), tok)


def send(sub, payload):
    try:
        webpush(sub, json.dumps(payload), vapid_private_key=VAPID,
                vapid_claims={"sub": "mailto:notify@wiesenweg6.de"}, ttl=3600)
        return True
    except WebPushException as e:
        status = e.response.status_code if e.response is not None else None
        log.warning("Push failed (%s): %s", status, e)
        if status in (404, 410):
            STORE.drop(sub["endpoint"])
        return False
    except Exception as e:  # malformed subscription, network error, ...
        log.warning("Push error: %s", e)
        return False


def fan_out(topic, payload):
    subs = STORE.for_topic(topic)
    ok = sum(1 for s in subs if send(s, payload))
    log.info("Topic %s: sent %d/%d", topic, ok, len(subs))


# ---------- HTTP ----------
routes = web.RouteTableDef()


@routes.get("/")
async def index(request):
    return web.FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-cache"})


@routes.get("/sw.js")
async def sw(request):
    return web.FileResponse(os.path.join(STATIC, "sw.js"), headers={"Cache-Control": "no-cache"})


@routes.get("/manifest.json")
async def manifest(request):
    return web.json_response({
        "name": "Wiesenweg 6 Benachrichtigungen", "short_name": "Wiesenweg 6",
        "start_url": "/", "display": "standalone",
        "background_color": "#07070d", "theme_color": "#07070d",
        "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
    })


@routes.get("/icon.svg")
async def icon(request):
    return web.FileResponse(os.path.join(STATIC, "icon.svg"))


@routes.post("/api/login")
async def login(request):
    body = await request.json()
    if not PASSWORD or not hmac.compare_digest(str(body.get("password", "")), PASSWORD):
        await asyncio.sleep(1.5)
        return web.json_response({"ok": False}, status=401)
    resp = web.json_response({"ok": True})
    resp.set_cookie(COOKIE, sign("eg:" + secrets.token_hex(8)), max_age=COOKIE_AGE,
                    httponly=True, secure=True, samesite="Strict")
    return resp


@routes.get("/api/state")
async def state(request):
    if not authed(request):
        return web.json_response({"auth": False}, status=401)
    return web.json_response({"auth": True, "vapid": VAPID_PUBLIC, "topics": TOPICS})


@routes.post("/api/subscription")
async def subscription(request):
    if not authed(request):
        return web.json_response({"ok": False}, status=401)
    body = await request.json()
    sub = body.get("sub") or {}
    if not str(sub.get("endpoint", "")).startswith("https://"):
        return web.json_response({"ok": False}, status=400)
    valid = {t["id"] for t in TOPICS}
    topics = [t for t in body.get("topics", []) if t in valid]
    if topics:
        STORE.put(sub, topics)
    else:
        STORE.drop(sub["endpoint"])
    return web.json_response({"ok": True, "topics": topics})


@routes.post("/api/topics")
async def topics_of(request):
    if not authed(request):
        return web.json_response({"ok": False}, status=401)
    body = await request.json()
    entry = STORE.subs.get(body.get("endpoint", ""))
    return web.json_response({"topics": entry["topics"] if entry else []})


@routes.post("/api/test")
async def test(request):
    if not authed(request):
        return web.json_response({"ok": False}, status=401)
    body = await request.json()
    entry = STORE.subs.get(body.get("endpoint", ""))
    if not entry:
        return web.json_response({"ok": False}, status=404)
    ok = await asyncio.get_running_loop().run_in_executor(
        None, send, entry["sub"], {"title": "Testnachricht", "body": "Benachrichtigungen funktionieren.", "tag": "test"})
    return web.json_response({"ok": ok})


@web.middleware
async def security_headers(request, handler):
    resp = await handler(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


# ---------- MQTT ----------
async def mqtt_config():
    token = os.environ.get("SUPERVISOR_TOKEN")
    if token:
        async with ClientSession() as s:
            async with s.get("http://supervisor/services/mqtt",
                             headers={"Authorization": "Bearer " + token}) as r:
                data = (await r.json())["data"]
                return data["host"], int(data["port"]), data.get("username"), data.get("password")
    return os.environ.get("MQTT_HOST", "localhost"), int(os.environ.get("MQTT_PORT", "1883")), None, None


def start_mqtt(host, port, user, pw, loop):
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="eg_notify")
    if user:
        client.username_pw_set(user, pw)

    def on_connect(c, userdata, flags, rc, props=None):
        log.info("MQTT connected (%s)", rc)
        c.subscribe(TOPIC_PREFIX + "#")

    def on_message(c, userdata, msg):
        topic = msg.topic[len(TOPIC_PREFIX):]
        try:
            payload = json.loads(msg.payload.decode() or "{}")
        except ValueError:
            payload = {"body": msg.payload.decode()}
        payload.setdefault("title", "Wiesenweg 6")
        payload.setdefault("tag", topic)
        if msg.retain:
            return
        loop.run_in_executor(None, fan_out, topic, payload)

    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(5, 60)
    client.connect_async(host, port, 30)
    client.loop_start()
    return client


async def main():
    if not PASSWORD:
        log.warning("No password set in app options - login is impossible until one is configured")
    loop = asyncio.get_running_loop()
    try:
        host, port, user, pw = await mqtt_config()
        start_mqtt(host, port, user, pw, loop)
    except Exception as e:  # keep the web UI alive even without MQTT
        log.error("MQTT setup failed: %s", e)
    app = web.Application(middlewares=[security_headers])
    app.add_routes(routes)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", 8080).start()
    log.info("Listening on :8080 with %d subscriptions", len(STORE.subs))
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())

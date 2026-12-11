"""
ATLAS — Phase 8 Smart Home MCP Server (Tuya / Smart Life Local LAN + Cloud + Simulator)
Role: Controls Wi-Fi smart bulbs (including Havells Glamax 9W RGBCCT / Wipro / Syska),
      ceiling fans, and smart plugs via direct Tuya Wi-Fi LAN (`tinytuya`),
      Tuya OpenAPI Cloud fallback, or built-in offline demo simulation.
Depends on: json, pathlib, tinytuya (optional, auto-fallback to simulator/cloud)
"""

import json
import os
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import tinytuya  # type: ignore
except Exception:
    tinytuya = None

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "data"
DEVICES_PATH = DATA_DIR / "smarthome_devices.json"

COLOR_MAP: Dict[str, Tuple[int, int, int]] = {
    "red": (255, 25, 25),
    "green": (25, 235, 65),
    "blue": (25, 95, 255),
    "purple": (175, 45, 255),
    "violet": (155, 45, 255),
    "magenta": (255, 40, 180),
    "pink": (255, 105, 180),
    "cyan": (0, 225, 255),
    "teal": (0, 185, 175),
    "yellow": (255, 215, 20),
    "orange": (255, 115, 15),
}

DEFAULT_DEMO_DEVICES: List[Dict[str, Any]] = [
    {
        "id": "demo_bedroom_bulb",
        "name": "Bedroom Bulb",
        "brand": "Havells Glamax 9W RGB",
        "room": "Bedroom",
        "category": "light",
        "driver": "simulator",
        "tuya_id": "",
        "local_key": "",
        "ip": "",
        "version": 3.3,
        "is_on": False,
        "brightness": 80,
        "color": "warm_white",
        "speed": 0,
        "online": True,
        "updated_at": "",
    },
    {
        "id": "demo_bedroom_fan",
        "name": "Ceiling Fan",
        "brand": "Smart Fan Switch",
        "room": "Bedroom",
        "category": "fan",
        "driver": "simulator",
        "tuya_id": "",
        "local_key": "",
        "ip": "",
        "version": 3.3,
        "is_on": False,
        "brightness": 0,
        "color": "",
        "speed": 60,
        "online": True,
        "updated_at": "",
    },
    {
        "id": "demo_desk_plug",
        "name": "Desk Smart Plug",
        "brand": "Smart Plug 10A",
        "room": "Study",
        "category": "switch",
        "driver": "simulator",
        "tuya_id": "",
        "local_key": "",
        "ip": "",
        "version": 3.3,
        "is_on": False,
        "brightness": 0,
        "color": "",
        "speed": 0,
        "online": True,
        "updated_at": "",
    },
]


def load_devices() -> List[Dict[str, Any]]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not DEVICES_PATH.exists():
        seeded = [dict(d) for d in DEFAULT_DEMO_DEVICES]
        save_devices(seeded)
        return seeded
    try:
        raw = json.loads(DEVICES_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return raw
    except Exception:
        pass
    return [dict(d) for d in DEFAULT_DEMO_DEVICES]


def save_devices(devices: List[Dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DEVICES_PATH.write_text(json.dumps(devices, indent=2), encoding="utf-8")


def _tuya_creds() -> Tuple[str, str, str, str]:
    access_id = os.environ.get("TUYA_ACCESS_ID", "").strip()
    access_secret = os.environ.get("TUYA_ACCESS_SECRET", "").strip()
    uid = os.environ.get("TUYA_USER_UID", "").strip()
    region = os.environ.get("TUYA_REGION", "in").strip().lower() or "in"
    if not (access_id and access_secret):
        try:
            sys.path.insert(0, str(ROOT_DIR))
            from orchestrator.config_manager import get_secret
            access_id = access_id or (get_secret("TUYA_ACCESS_ID") or "")
            access_secret = access_secret or (get_secret("TUYA_ACCESS_SECRET") or "")
            uid = uid or (get_secret("TUYA_USER_UID") or "")
            region = (get_secret("TUYA_REGION") or region or "in").lower()
        except Exception:
            pass
    return access_id, access_secret, uid, region


def _parse_rgb_or_white(color_str: str) -> Tuple[str, Optional[Tuple[int, int, int]], Optional[int]]:
    """
    Returns ("white", None, colour_temp_pct_0_100) OR ("colour", (r, g, b), None).
    """
    c = (color_str or "").strip().lower().replace("-", " ").replace("_", " ")
    if not c or c in ("warm", "warm white", "soft white"):
        return ("white", None, 20)
    if c in ("cool", "cool white", "daylight", "white", "bright white"):
        return ("white", None, 90)
    if c in ("neutral", "neutral white"):
        return ("white", None, 55)
    m_hex = re.fullmatch(r"#?([0-9a-f]{6})", c)
    if m_hex:
        hx = m_hex.group(1)
        return ("colour", (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)), None)
    for cname, rgb in COLOR_MAP.items():
        if cname in c:
            return ("colour", rgb, None)
    return ("white", None, None)


def _match_device(
    devices: List[Dict[str, Any]],
    query: str,
    category: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    candidates = [d for d in devices if not category or d.get("category") == category]
    if not candidates:
        candidates = list(devices)

    q = (query or "").strip().lower()
    if not q:
        return candidates[0] if len(candidates) == 1 else (candidates[0] if candidates else None)

    for d in candidates:
        if q == str(d.get("id", "")).lower() or q == str(d.get("name", "")).lower():
            return d
    for d in candidates:
        hay = f"{d.get('name', '')} {d.get('room', '')} {d.get('brand', '')}".lower()
        if q in hay:
            return d

    # Token overlap fallback ("bedroom havells light" -> "Bedroom Bulb")
    tokens = [t for t in re.split(r"\W+", q) if t and t not in {"my", "the", "a", "bulb", "light", "lamp", "fan", "plug", "switch", "smart", "havells", "device"}]
    if tokens:
        best, best_score = None, 0
        for d in candidates:
            hay = f"{d.get('name', '')} {d.get('room', '')} {d.get('brand', '')}".lower()
            score = sum(1 for tok in tokens if tok in hay)
            if score > best_score:
                best, best_score = d, score
        if best and best_score > 0:
            return best

    # Single device fallback inside requested category (e.g. "turn on my havells bulb" when 1 bulb exists)
    if category:
        cat_only = [d for d in devices if d.get("category") == category]
        if len(cat_only) == 1:
            return cat_only[0]
    return None


def _map_tuya_category(tuya_cat: str, name: str) -> str:
    cat = (tuya_cat or "").lower()
    nm = (name or "").lower()
    if cat in ("dj", "dd", "dc", "xdd", "fwl", "fwd", "gyd", "jsq") or any(w in nm for w in ("bulb", "light", "lamp", "glamax", "led")):
        return "light"
    if cat in ("fs", "fskg", "fsd") or "fan" in nm:
        return "fan"
    return "switch"


def _send_lan_light(dev: Dict[str, Any], desired_on: Optional[bool], brightness: Optional[int], color: str) -> Optional[str]:
    if not tinytuya or not (dev.get("tuya_id") and dev.get("ip") and dev.get("local_key")):
        return None
    bulb = tinytuya.BulbDevice(
        dev_id=dev["tuya_id"],
        address=dev["ip"],
        local_key=dev["local_key"],
        version=float(dev.get("version") or 3.3),
    )
    bulb.set_socketTimeout(3)
    if desired_on is True:
        bulb.turn_on()
    elif desired_on is False:
        bulb.turn_off()
        return "tuya_lan"

    if brightness is not None:
        pct = max(1, min(100, int(brightness)))
        mode, rgb, ctemp = _parse_rgb_or_white(color)
        if mode == "colour" and rgb:
            bulb.set_colour(rgb[0], rgb[1], rgb[2])
        bulb.set_brightness_percentage(pct)
    elif color:
        mode, rgb, ctemp = _parse_rgb_or_white(color)
        if mode == "colour" and rgb:
            bulb.set_colour(rgb[0], rgb[1], rgb[2])
        elif ctemp is not None:
            bulb.set_white_percentage(int(dev.get("brightness") or 80), ctemp)
    return "tuya_lan"


def _send_lan_switch_or_fan(dev: Dict[str, Any], desired_on: Optional[bool], speed: Optional[int]) -> Optional[str]:
    if not tinytuya or not (dev.get("tuya_id") and dev.get("ip") and dev.get("local_key")):
        return None
    d = tinytuya.OutletDevice(
        dev_id=dev["tuya_id"],
        address=dev["ip"],
        local_key=dev["local_key"],
        version=float(dev.get("version") or 3.3),
    )
    d.set_socketTimeout(3)
    if desired_on is True:
        d.turn_on()
    elif desired_on is False:
        d.turn_off()
    if speed is not None and dev.get("category") == "fan":
        pct = max(1, min(100, int(speed)))
        d.set_value(3, pct)
    return "tuya_lan"


def _send_tuya_cloud_commands(dev: Dict[str, Any], commands: List[Dict[str, Any]]) -> Tuple[bool, str]:
    if not tinytuya or not dev.get("tuya_id"):
        return False, "Missing tinytuya or Tuya device ID"
    access_id, access_secret, uid, region = _tuya_creds()
    if not (access_id and access_secret):
        return False, "Missing TUYA_ACCESS_ID or TUYA_ACCESS_SECRET"
    cloud = tinytuya.Cloud(
        apiRegion=region,
        apiKey=access_id,
        apiSecret=access_secret,
        apiDeviceID=dev["tuya_id"],
    )
    res = cloud.sendcommand(dev["tuya_id"], {"commands": commands})
    if isinstance(res, dict) and res.get("success"):
        return True, "tuya_cloud"
    return False, f"Tuya cloud error: {res}"


def handle_list_smart_devices(room: str = "", category: str = "") -> Dict[str, Any]:
    devices = load_devices()
    filtered = devices
    if room.strip():
        r = room.strip().lower()
        filtered = [d for d in filtered if r in str(d.get("room", "")).lower()]
    if category.strip():
        c = category.strip().lower()
        filtered = [d for d in filtered if c == str(d.get("category", "")).lower()]
    return {
        "status": "success",
        "data": {
            "devices": filtered,
            "count": len(filtered),
            "tinytuya_installed": tinytuya is not None,
        },
    }


def handle_control_smart_light(
    device_name: str = "",
    state: str = "on",
    brightness: Optional[int] = None,
    color: str = "",
) -> Dict[str, Any]:
    devices = load_devices()
    dev = _match_device(devices, device_name, category="light")
    if not dev:
        return {"status": "error", "reason": "not_found", "message": f"No smart bulb matched '{device_name}'.", "retryable": False}

    st_low = (state or "on").strip().lower()
    desired_on: Optional[bool]
    if st_low in ("on", "true", "enable", "start"):
        desired_on = True
    elif st_low in ("off", "false", "disable", "stop"):
        desired_on = False
    elif st_low == "toggle":
        desired_on = not bool(dev.get("is_on"))
    else:
        desired_on = True if (brightness is not None or color) else True

    transport = "simulator"
    driver = dev.get("driver", "simulator")
    if driver in ("tuya_lan", "tuya_cloud"):
        lan_err = None
        if dev.get("ip") and dev.get("local_key"):
            try:
                res_t = _send_lan_light(dev, desired_on, brightness, color)
                if res_t:
                    transport = res_t
            except Exception as exc:
                lan_err = str(exc)
        if transport == "simulator":
            cmds: List[Dict[str, Any]] = []
            if desired_on is not None:
                cmds.append({"code": "switch_led", "value": desired_on})
            if brightness is not None and desired_on is not False:
                pct = max(1, min(100, int(brightness)))
                cmds.append({"code": "bright_value_v2", "value": int(10 + (pct / 100.0) * 990)})
            if color and desired_on is not False:
                mode, rgb, ctemp = _parse_rgb_or_white(color)
                if mode == "colour" and rgb:
                    import colorsys
                    h, s, v = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
                    cmds.append({"code": "work_mode", "value": "colour"})
                    cmds.append({"code": "colour_data_v2", "value": {"h": int(h * 360), "s": int(s * 1000), "v": int(v * 1000)}})
                elif ctemp is not None:
                    cmds.append({"code": "work_mode", "value": "white"})
                    cmds.append({"code": "temp_value_v2", "value": int((ctemp / 100.0) * 1000)})
            ok, msg = _send_tuya_cloud_commands(dev, cmds or [{"code": "switch_led", "value": bool(desired_on)}])
            if ok:
                transport = "tuya_cloud"
            else:
                return {"status": "error", "reason": "device_unreachable", "message": lan_err or msg, "retryable": True}

    if desired_on is not None:
        dev["is_on"] = desired_on
    if brightness is not None:
        dev["brightness"] = max(1, min(100, int(brightness)))
        if desired_on is None:
            dev["is_on"] = True
    if color.strip():
        dev["color"] = color.strip().lower()
    dev["updated_at"] = datetime.now().isoformat(timespec="seconds")
    save_devices(devices)

    return {
        "status": "success",
        "data": {
            "id": dev["id"],
            "name": dev["name"],
            "room": dev.get("room", ""),
            "is_on": dev["is_on"],
            "brightness": dev.get("brightness", 80),
            "color": dev.get("color", "warm_white"),
            "transport": transport,
        },
    }


def handle_control_smart_fan(
    device_name: str = "",
    state: str = "on",
    speed: Optional[int] = None,
) -> Dict[str, Any]:
    devices = load_devices()
    dev = _match_device(devices, device_name, category="fan")
    if not dev:
        return {"status": "error", "reason": "not_found", "message": f"No smart fan matched '{device_name}'.", "retryable": False}

    st_low = (state or "on").strip().lower()
    if st_low in ("off", "false", "stop"):
        desired_on = False
    elif st_low == "toggle":
        desired_on = not bool(dev.get("is_on"))
    else:
        desired_on = True

    transport = "simulator"
    driver = dev.get("driver", "simulator")
    if driver in ("tuya_lan", "tuya_cloud"):
        lan_err = None
        if dev.get("ip") and dev.get("local_key"):
            try:
                res_t = _send_lan_switch_or_fan(dev, desired_on, speed)
                if res_t:
                    transport = res_t
            except Exception as exc:
                lan_err = str(exc)
        if transport == "simulator":
            cmds = [{"code": "switch", "value": desired_on}]
            if speed is not None and desired_on:
                cmds.append({"code": "fan_speed_percent", "value": max(1, min(100, int(speed)))})
            ok, msg = _send_tuya_cloud_commands(dev, cmds)
            if ok:
                transport = "tuya_cloud"
            else:
                return {"status": "error", "reason": "device_unreachable", "message": lan_err or msg, "retryable": True}

    dev["is_on"] = desired_on
    if speed is not None:
        dev["speed"] = max(1, min(100, int(speed)))
    dev["updated_at"] = datetime.now().isoformat(timespec="seconds")
    save_devices(devices)

    return {
        "status": "success",
        "data": {
            "id": dev["id"],
            "name": dev["name"],
            "room": dev.get("room", ""),
            "is_on": dev["is_on"],
            "speed": dev.get("speed", 60),
            "transport": transport,
        },
    }


def handle_control_smart_switch(device_name: str = "", state: str = "on") -> Dict[str, Any]:
    devices = load_devices()
    q = (device_name or "").strip().lower()
    st_low = (state or "on").strip().lower()
    desired_on = False if st_low in ("off", "false", "stop") else True

    if q in ("all", "everything", "all devices"):
        updated = []
        for d in devices:
            cat = d.get("category")
            if cat == "light":
                r = handle_control_smart_light(d["id"], "on" if desired_on else "off")
            elif cat == "fan":
                r = handle_control_smart_fan(d["id"], "on" if desired_on else "off")
            else:
                r = handle_control_smart_switch(d["id"], "on" if desired_on else "off")
            if r.get("status") == "success":
                updated.append(d["name"])
        return {"status": "success", "data": {"target": "all", "is_on": desired_on, "updated": updated}}

    dev = _match_device(devices, device_name, category=None)
    if not dev:
        return {"status": "error", "reason": "not_found", "message": f"No smart device matched '{device_name}'.", "retryable": False}
    if dev.get("category") == "light":
        return handle_control_smart_light(dev["id"], state=state)
    if dev.get("category") == "fan":
        return handle_control_smart_fan(dev["id"], state=state)

    if st_low == "toggle":
        desired_on = not bool(dev.get("is_on"))

    transport = "simulator"
    driver = dev.get("driver", "simulator")
    if driver in ("tuya_lan", "tuya_cloud"):
        lan_err = None
        if dev.get("ip") and dev.get("local_key"):
            try:
                res_t = _send_lan_switch_or_fan(dev, desired_on, None)
                if res_t:
                    transport = res_t
            except Exception as exc:
                lan_err = str(exc)
        if transport == "simulator":
            ok, msg = _send_tuya_cloud_commands(dev, [{"code": "switch_1", "value": desired_on}])
            if ok:
                transport = "tuya_cloud"
            else:
                return {"status": "error", "reason": "device_unreachable", "message": lan_err or msg, "retryable": True}

    dev["is_on"] = desired_on
    dev["updated_at"] = datetime.now().isoformat(timespec="seconds")
    save_devices(devices)
    return {
        "status": "success",
        "data": {
            "id": dev["id"],
            "name": dev["name"],
            "room": dev.get("room", ""),
            "is_on": dev["is_on"],
            "transport": transport,
        },
    }


def sync_tuya_devices() -> Dict[str, Any]:
    """Pulls real devices from Tuya/Smart Life Cloud and scans local Wi-Fi for direct LAN control."""
    if tinytuya is None:
        return {"ok": False, "error": "tinytuya Python package is not installed."}
    access_id, access_secret, uid, region = _tuya_creds()

    lan_found: Dict[str, Dict[str, Any]] = {}
    try:
        scanned = tinytuya.deviceScan(verbose=False, maxretry=2) or {}
        for ip, info in scanned.items():
            gw = info.get("gwId") or info.get("id")
            if gw:
                lan_found[gw] = {"ip": ip, "version": info.get("version") or 3.3}
    except Exception:
        pass

    devices = load_devices()
    # Replace demo devices once real devices sync in cleanly
    real_devices = [d for d in devices if not str(d.get("id", "")).startswith("demo_")]

    cloud_count = 0
    if access_id and access_secret:
        try:
            cloud = tinytuya.Cloud(apiRegion=region, apiKey=access_id, apiSecret=access_secret, apiDeviceID=uid or None)
            fetched = cloud.getdevices(verbose=False) or []
            if isinstance(fetched, list):
                existing_by_tuya = {d.get("tuya_id"): d for d in real_devices if d.get("tuya_id")}
                for item in fetched:
                    tid = item.get("id", "")
                    if not tid:
                        continue
                    cloud_count += 1
                    name = item.get("name") or f"Device {tid[-4:]}"
                    lan_meta = lan_found.get(tid, {})
                    ip_addr = lan_meta.get("ip") or item.get("ip") or ""
                    local_key = item.get("key") or ""
                    driver = "tuya_lan" if (ip_addr and local_key) else "tuya_cloud"
                    cat = _map_tuya_category(item.get("category", ""), name)
                    rec = existing_by_tuya.get(tid) or {
                        "id": f"tuya_{tid[:10]}",
                        "is_on": False,
                        "brightness": 80,
                        "color": "warm_white",
                        "speed": 60,
                    }
                    rec.update({
                        "name": name,
                        "brand": item.get("product_name") or "Tuya / Smart Life",
                        "room": item.get("room") or rec.get("room") or "Home",
                        "category": cat,
                        "driver": driver,
                        "tuya_id": tid,
                        "local_key": local_key or rec.get("local_key", ""),
                        "ip": ip_addr or rec.get("ip", ""),
                        "version": float(lan_meta.get("version") or rec.get("version") or 3.3),
                        "online": bool(item.get("online", True)),
                        "updated_at": datetime.now().isoformat(timespec="seconds"),
                    })
                    if tid not in existing_by_tuya:
                        real_devices.append(rec)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "lan_discovered": len(lan_found)}

    if real_devices:
        save_devices(real_devices)
    return {
        "ok": True,
        "synced_cloud": cloud_count,
        "lan_discovered": len(lan_found),
        "devices": load_devices(),
    }


def add_manual_device(payload: Dict[str, Any]) -> Dict[str, Any]:
    name = str(payload.get("name", "")).strip()
    if not name:
        return {"ok": False, "error": "Device name is required."}
    devices = load_devices()
    # Replace demo defaults only when user adds a real Tuya/LAN hardware device
    tuya_id = str(payload.get("tuya_id", "")).strip()
    local_key = str(payload.get("local_key", "")).strip()
    ip = str(payload.get("ip", "")).strip()
    is_real_tuya = bool(tuya_id)
    if is_real_tuya:
        devices = [d for d in devices if not str(d.get("id", "")).startswith("demo_")]

    driver = "tuya_lan" if (tuya_id and local_key and ip) else ("tuya_cloud" if tuya_id else "simulator")
    dev_id = str(payload.get("id") or f"dev_{uuid.uuid4().hex[:8]}").strip()
    rec = {
        "id": dev_id,
        "name": name,
        "brand": str(payload.get("brand", "")).strip() or ("Havells / Tuya Wi-Fi" if is_real_tuya else "Virtual Device"),
        "room": str(payload.get("room", "")).strip() or "Home",
        "category": str(payload.get("category", "light")).strip().lower() or "light",
        "driver": driver,
        "tuya_id": tuya_id,
        "local_key": local_key,
        "ip": ip,
        "version": float(payload.get("version") or 3.3),
        "is_on": False,
        "brightness": 80,
        "color": "warm_white",
        "speed": 60,
        "online": True,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    devices.append(rec)
    save_devices(devices)
    return {"ok": True, "device": rec, "devices": devices}


def remove_device(device_id: str) -> Dict[str, Any]:
    did = (device_id or "").strip()
    devices = [d for d in load_devices() if d.get("id") != did]
    save_devices(devices)
    return {"ok": True, "removed": did, "devices": devices}


TOOLS_SCHEMA = [
    {
        "name": "list_smart_devices",
        "description": "Lists paired smart home bulbs, ceiling fans, and smart plugs with current power, brightness, color, or fan speed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "room": {"type": "string", "description": "Optional room filter (e.g. 'Bedroom', 'Living Room')."},
                "category": {"type": "string", "description": "Optional device type: light | fan | switch"},
            },
        },
    },
    {
        "name": "control_smart_light",
        "description": "Turns a smart bulb (e.g. Havells Glamax 9W Wi-Fi bulb, bedroom light) ON/OFF or changes brightness (1-100%) and color ('warm white', 'cool white', 'blue', 'red', '#FF8800').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_name": {"type": "string", "description": "Bulb name or room (e.g. 'Bedroom Bulb', 'Havells', 'desk lamp')."},
                "state": {"type": "string", "description": "on | off | toggle"},
                "brightness": {"type": "integer", "description": "Optional brightness percentage 1-100."},
                "color": {"type": "string", "description": "Optional color name or hex ('warm white', 'cool white', 'red', 'blue', '#FFD700')."},
            },
        },
    },
    {
        "name": "control_smart_fan",
        "description": "Turns a smart ceiling/room fan ON/OFF or adjusts speed percentage (1-100%).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_name": {"type": "string", "description": "Fan name or room (e.g. 'Ceiling Fan', 'Bedroom fan')."},
                "state": {"type": "string", "description": "on | off | toggle"},
                "speed": {"type": "integer", "description": "Optional fan speed 1-100."},
            },
        },
    },
    {
        "name": "control_smart_switch",
        "description": "Turns any smart plug, switch, or 'all' smart home devices ON/OFF.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_name": {"type": "string", "description": "Device name (e.g. 'Desk Smart Plug' or 'all')."},
                "state": {"type": "string", "description": "on | off | toggle"},
            },
            "required": ["device_name", "state"],
        },
    },
]


def dispatch_tool(tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if tool_name == "list_smart_devices":
        return handle_list_smart_devices(args.get("room", ""), args.get("category", ""))
    if tool_name == "control_smart_light":
        return handle_control_smart_light(
            args.get("device_name", ""),
            args.get("state", "on"),
            args.get("brightness"),
            args.get("color", ""),
        )
    if tool_name == "control_smart_fan":
        return handle_control_smart_fan(
            args.get("device_name", ""),
            args.get("state", "on"),
            args.get("speed"),
        )
    if tool_name == "control_smart_switch":
        return handle_control_smart_switch(args.get("device_name", ""), args.get("state", "on"))
    return {"status": "error", "reason": "not_found", "message": f"Tool '{tool_name}' not found on smarthome server.", "retryable": False}


def main() -> None:
    sys.stderr.write("[SMARTHOME]: Smart Home MCP server active (Tuya LAN/Cloud + Simulator)\n")
    sys.stderr.flush()
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line_str = line.strip()
        if not line_str:
            continue
        try:
            req = json.loads(line_str)
        except json.JSONDecodeError:
            continue

        req_id = req.get("id")
        method = req.get("method")

        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "atlas-smarthome-server", "version": "1.0.0"},
                },
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SCHEMA}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        elif method == "tools/call":
            params = req.get("params", {})
            res = dispatch_tool(params.get("name", ""), params.get("arguments", {}) or {})
            is_error = res.get("status") == "error"
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res)}],
                    "isError": is_error,
                },
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()

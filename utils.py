import exceptions
import DomoticzEx as Domoticz

# States that trigger a Domoticz widget update
stateSet = {
    "core:ClosureState",
    "core:OpenClosedState",
    "core:LuminanceState",
    "core:DeploymentState",
    "core:OpenClosedPartialState",
    "core:OpenClosedPedestrianState",
    "core:SlateOrientationState",
    "core:OnOffState",
    "core:TemperatureState",
    "core:RSSILevelState",
    "core:StatusState",
    "core:BatteryLevelState",
    "core:BatteryState",
    "core:BatteryDiscreteLevelState",
}

# Battery states, most precise first: io devices on battery (e.g. battery
# roller shutters, issue #126) report a percentage and/or a discrete level.
BATTERY_STATES = (
    "core:BatteryLevelState",
    "core:BatteryState",
    "core:BatteryDiscreteLevelState",
)

# Discrete battery values (core:BatteryState / core:BatteryDiscreteLevelState)
# mapped to a Domoticz BatteryLevel percentage.
_BATTERY_DISCRETE_LEVELS = {
    "full": 100,
    "good": 100,
    "normal": 75,
    "medium": 50,
    "low": 25,
    "verylow": 10,
    "critical": 5,
}


def battery_to_level(value):
    """Map a battery state value to a Domoticz BatteryLevel (0-100), or None
    when it is not recognised. Accepts 80, 80.0, "80" and "80%" as well as
    the discrete values full/normal/medium/low/verylow/good/critical."""
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _BATTERY_DISCRETE_LEVELS:
            return _BATTERY_DISCRETE_LEVELS[text]
        value = text.rstrip("%").strip()
    try:
        level = float(value)
    except (ValueError, TypeError):
        return None
    return int(round(max(0.0, min(level, 100.0))))

SIGNAL_PREFIX = "Signal: "
# Prefixes of earlier versions, replaced by the current line
_OLD_SIGNAL_PREFIXES = ("Signaal: ",)


def description_with_signal(description, rssi):
    """Return description with its "Signal: NN%" line set to rssi, keeping
    any other text the user wrote."""
    lines = [line for line in (description or "").splitlines()
             if not line.startswith((SIGNAL_PREFIX,) + _OLD_SIGNAL_PREFIXES)]
    lines.append("{}{}%".format(SIGNAL_PREFIX, int(round(float(rssi)))))
    return "\n".join(lines)


def rssi_to_signal_level(value):
    """Map core:RSSILevelState (0-100) to a Domoticz SignalLevel (0-10),
    or None when the value is not numeric."""
    try:
        rssi = float(value)
    except (ValueError, TypeError):
        return None
    return int(round(max(0.0, min(rssi, 100.0)) / 10))

def debug(msg, *args):
    """Debug line in the Domoticz log (shown when the plugin's Debug is on).
    Replaces the Python logging module, whose output never reached the
    Domoticz log."""
    Domoticz.Debug(str(msg) % args if args else str(msg))


# (connect, read) timeout for the Somfy APIs: an unreachable box or cloud
# fails after 3 s instead of blocking the Domoticz thread for the full 10 s.
REQUEST_TIMEOUT = (3, 10)


def masked_headers(headers):
    """Return response/request headers with authentication data redacted."""
    masked = dict(headers)
    for key in list(masked):
        if key.lower() in ("authorization", "cookie", "set-cookie"):
            masked[key] = "***"
    return masked


# Supported uiClasses for io:// and rts:// devices
_SUPPORTED_IO_CLASSES = {
    "RollerShutter",
    "LightSensor",
    "ExteriorScreen",
    "Screen",
    "Awning",
    "Pergola",
    "GarageDoor",
    "Gate",
    "Window",
    "VenetianBlind",
    "ExteriorVenetianBlind",
    "Light",
    "TemperatureSensor"
}


def has_state(device, state_name):
    """True when the device definition or its current states list state_name."""
    definition_states = device.get("definition", {}).get("states", [])
    if any(s.get("qualifiedName") == state_name for s in definition_states):
        return True
    return any(s.get("name") == state_name for s in device.get("states", []))


def is_temperature_device(device):
    """Temperature-only devices: TemperatureSensor sub-devices, or io devices of an
    otherwise unsupported class (e.g. a remote) that report core:TemperatureState."""
    if not device["deviceURL"].startswith("io://"):
        return False
    ui_class = device["definition"]["uiClass"]
    if ui_class == "TemperatureSensor":
        return True
    return ui_class not in _SUPPORTED_IO_CLASSES and has_state(device, "core:TemperatureState")


def is_cycle_device(device):
    """True for devices that only accept the sequential "cycle" command and
    no open/close (e.g. rts:GarageDoor4TRTSComponent, issue #121)."""
    commands = {c.get("commandName") for c in device.get("definition", {}).get("commands", [])}
    return "cycle" in commands and not commands & {"open", "close"}


def partial_alias(device):
    """Alias id of the device's "partial" (ventilation) position, from the
    core:SupportedAliases attribute, or None when it has none."""
    for attribute in device.get("attributes", []):
        if attribute.get("name") != "core:SupportedAliases":
            continue
        for alias in attribute.get("value") or []:
            if alias.get("type") == "partial" and alias.get("id") is not None:
                alias_id = str(alias["id"])
                return int(alias_id) if alias_id.isdigit() else alias_id
    return None


def filter_devices(Data):
    debug("start filter devices")

    if not any("uiClass" in str(d.get("definition", {})) for d in Data):
        Domoticz.Error("filter_devices: missing uiClass in response")
        debug(str(Data))
        return []

    filtered_devices = []
    for device in Data:
        ui_class  = device["definition"]["uiClass"]
        device_url = device["deviceURL"]
        debug("filter_devices: Device name: " + device["label"] + " Device class: " + ui_class)

        is_io_or_rts = device_url.startswith("io://") or device_url.startswith("rts://")
        is_supported_io = ui_class in _SUPPORTED_IO_CLASSES and is_io_or_rts
        if ui_class in ("Light", "TemperatureSensor") and not device_url.startswith("io://"):
            # Only io lights/sensors report state; RTS lights are not supported
            is_supported_io = False
        if is_supported_io or is_temperature_device(device):
            filtered_devices.append(device)
            debug("supported device found: " + str(device))
        else:
            debug("unsupported device found: " + str(device))
            # Shown in the Domoticz log with plugin debug on, to identify devices to support
            Domoticz.Debug(
                "Unsupported device: '{}' uiClass={} controllableName={} url={} states={}".format(
                    device.get("label"), ui_class,
                    device.get("controllableName"), device_url,
                    [s.get("name") for s in device.get("states", [])],
                )
            )

    debug("finished filter devices")
    return filtered_devices


def filter_states(Data):
    """Filters relevant state data from a device setup API reply."""
    debug("start filter states")
    filtered_states = []

    for device in Data:
        device_url   = device["deviceURL"]
        device_class = device["definition"]["uiClass"]

        if "states" not in device:
            continue

        state_list = [
            state for state in device["states"]
            if state["name"] in stateSet
        ]

        if state_list:
            filtered_states.append({
                "deviceURL":    device_url,
                "deviceStates": state_list,
                "deviceClass":  device_class,
                "name":         "DeviceState"
            })
            debug("Device state: " + str(filtered_states[-1]))

    return filtered_states


_GATEWAY_TYPES = {
    86: "Connexoon IO",
    87: "TaHoma",
    88: "TaHoma Switch",
    89: "Connexoon RTS",
    90: "TaHoma Beecon",
    101: "Cozytouch",
    136: "Rexel Energeasy Connect",
    137: "Hi Kumo",
    162: "Connexoon Window RTS",
}

# Fallback: map the first segment of gatewayId (e.g. "1237" in "1237-2024-7920")
# to a human-readable label for gateways that don't expose a numeric `type` field.
_GATEWAY_ID_PREFIXES = {
    "0240": "Connexoon IO",
    "1237": "TaHoma Switch",
    "2015": "TaHoma",
    "2110": "TaHoma v2",
}


def parse_gateway_info(gateways):
    """Extract a summary dict from the /setup/gateways API response.

    Returns a dict with keys: gateway_id, type_label, connectivity, protocol_version, mode.
    Falls back to empty strings when a field is missing.
    """
    if not gateways:
        return {}
    gw = gateways[0]
    gateway_id = gw.get("gatewayId", "")
    gw_type_int = gw.get("type")
    if gw_type_int is not None:
        type_label = _GATEWAY_TYPES.get(gw_type_int, f"Unknown ({gw_type_int})")
    else:
        prefix = gateway_id.split("-")[0] if gateway_id else ""
        type_label = _GATEWAY_ID_PREFIXES.get(prefix, "TaHoma")
    connectivity = gw.get("connectivity", {})
    return {
        "gateway_id":       gateway_id,
        "type_label":       type_label,
        "connectivity":     connectivity.get("status", ""),
        "protocol_version": connectivity.get("protocolVersion", ""),
        "mode":             gw.get("mode", ""),
    }


def response_json(response, action):
    """Return response JSON or raise a readable plugin exception."""
    try:
        return response.json()
    except ValueError as exc:
        body = getattr(response, "text", "")
        snippet = body.replace("\r", " ").replace("\n", " ")[:200]
        debug(
            "invalid JSON during " + action +
            ", status: " + str(getattr(response, "status_code", "unknown")) +
            ", body: " + snippet
        )
        raise exceptions.TahomaException("Invalid JSON response during " + action) from exc


def handle_response(response, action):
    """Raise an appropriate exception for non-2xx HTTP responses."""
    if 200 <= response.status_code < 300:
        return
    if 300 <= response.status_code < 400:
        debug("status code " + str(response.status_code) + " this is likely a bug")
        raise exceptions.TahomaException("failed request during " + action + ": " + str(response.status_code))
    elif response.status_code == 400:
        debug("status code " + str(response.status_code) + " bad request, check url or body")
        raise exceptions.TahomaException("failed request during " + action + ", check url or body: " + str(response.status_code))
    elif response.status_code == 401:
        debug("status code " + str(response.status_code) + " authorisation failed, check credentials")
        raise exceptions.AuthenticationFailure(action)
    elif response.status_code == 404:
        debug("status code " + str(response.status_code) + " server not found")
        raise exceptions.TahomaException("failed request during " + action + ", server not found: " + str(response.status_code))
    elif response.status_code >= 500:
        debug("status code " + str(response.status_code) + " a server sided problem")
        raise exceptions.TahomaException("failed request during " + action + ": " + str(response.status_code))
    else:
        debug("status code " + str(response.status_code))
        raise exceptions.TahomaException("failed request during " + action + ": " + str(response.status_code))

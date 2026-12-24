# 🏠 Somfy Tahoma/Connexoon Plugin for Domoticz
![Status](https://img.shields.io/badge/Status-Stable-brightgreen)
![Domoticz](https://img.shields.io/badge/Domoticz-Python%20Plugin%20Framework-blue)
![Python](https://img.shields.io/badge/Python-3.x-yellow)
![License](https://img.shields.io/badge/License-MIT-lightgrey)

Original script by [Nonolk](https://github.com/nonolk/domoticz_tahoma_blind).  
Special thanks to Jan-Jaap for supporting the conversion of plugin to local access.  

Domoticz plugin written in Python to support Somfy Tahoma/Connexoon devices.  
Supports both **Web (cloud)** and **Local API** access. Local API is recommended for reliability.

The plugin currently supports the following device types: roller shutters, blinds (with slat/orientation control), interior/exterior screens, awnings, pergolas, garage doors, windows, luminance sensors, and RTS devices (Open/Close only, no state feedback due to RTS limitations).
Supported devices:

- Roller shutters
- Screens (interior/exterior)
- Awning
- Pergolas
- Garage door
- Sliding Gate
- Windows
- Venetian blinds (positions + slats control)
- Exterior Venetian blinds
- Luminance sensor
- Light integrated in io garage door drives (e.g. Moto io), as On/Off switch
- io temperature sensors, including the sensor in remotes such as the Amy 1 io
- Ventilation position for garage doors that support it (push button)
- Sequential RTS garage door modules that only know `cycle` (e.g. `rts:GarageDoor4TRTSComponent`), as push button (open → stop → close → stop)
- RTS devices (Open/Close only, no state feedback)

## ⚠️ Important Notes
### Version 3.x
When upgrading to version 3.x, it is required to first remove all devices attached to the Somfy hardware. This has to do with the upgrade to the Domoticz Extended Framework, which enabled the slats/orientation control for the blinds.
 The plugin will not upgrade when there are still devices attached to the Somfy hardware.
### version 4.x
As of version 4.x the plugin supports local access to the Somfy box for both Tahoma and Connexoon. Additional installation steps mentioned below.

### Version 5.x
The current plugin version is **5.5.5**. Version 5.x includes:

- **Extended device support**  
  - Full venetian blinds: separate units for up/down and orientation.  
  - Exterior venetian blinds supported.  
  - Compatible position handling for roller shutters, screens and awnings.
  - Open/closed state updates for gates, garage doors and windows.
  - Luminance sensors supported.
  - Garage door drive lights (On/Off) and io temperature sensors supported.
  - io signal strength shown on the existing device (no extra devices): as signal level 0-10 in the Devices list and as the real value ("Signal: 82%") in the device description.
  - Devices the box reports as unavailable are marked as timed out (red) in Domoticz.
  - Battery level of battery-powered io devices (e.g. battery roller shutters) shown on the existing device as the Domoticz battery level.

- **Day/Night polling**  
  - Separate intervals for day and night, configurable via `config.txt` (`DAY_INTERVAL` / `NIGHT_INTERVAL`).  
  - Temporary fast polling after commands for faster status updates, configurable via `config.txt` (`TEMP_DELAY` / `TEMP_TIME`).  

- **Sunrise/Sunset awareness**  
  - Sunrise/sunset delays configurable via `config.txt` (`SUNRISE_DELAY` / `SUNSET_DELAY`).  
  - Polling interval automatically adjusts based on daylight hours.

- **Local API & token management**  
  - Automatic token generation & storage for Local API.  
  - Once a local token is stored, Local IP and Local PIN mode can start without contacting the Somfy cloud.
  - Web API still available but deprecated.  

- **Configuration via `config.txt`**  
  - Domoticz host/port, refresh intervals, sunrise/sunset delays, TEMP_DELAY/TIME.  
  - Reloaded once a day (after midnight); restart the plugin (not Domoticz) to apply a change right away.

- **Connection Status device**  
  - Automatically created in Domoticz to show connection state, gateway type, firmware version, and token info.  
  - Displays errors when the box is unreachable.

- **Improved logging & error handling**  
  - Debug logging toggled via the **Debug logging** field in the hardware settings.  
  - Passwords, gateway PINs, cookies and bearer tokens are redacted from debug output.
  - Commands received before Domoticz has initialized the device dictionary are queued for retry.
  - Only logs meaningful changes.  
  - Better handling of API and command errors. 

----------------------------------------------------------------------------------------------------------------------
⚠ **Somfy currently discourages the use of the Web API**  
The connection to Somfy Web may not work properly in the plugin.  
**It is therefore recommended to use Local API mode.** Refer to Somfy instructions to put your box in Developer Mode.

----------------------------------------------------------------------------------------------------------------------

## 🔑 Somfy Login
Before installation, register your Somfy products and add them to your Tahoma or Connexoon box:  
- [Create Somfy account](https://www.somfy.nl/nieuw-account-aanmaken)  
- [Tahoma login](https://www.tahomalink.com/enduser-mobile-web/steer-html5-client/tahoma/)

## 💻 Installation

### Prerequisites
1. A recent Domoticz installation with Python plugin support / Extended Plugin Framework enabled.  
2. Python 3 with the matching Python development package for your system.  
3. Follow the Domoticz guide on [Using Python Plugins](https://www.domoticz.com/wiki/Using_Python_plugins)  
4. Install required libraries:

```
sudo apt-get update
sudo apt-get install python3 python3-dev python3-requests python3-urllib3
```

Or install the Python dependencies with pip:

```
python3 -m pip install -r requirements.txt
```

`DomoticzEx` is provided by Domoticz and is not a pip dependency.

### 🖧 Setup Local API Access (Recommended)
1. First you need to enable developer mode on your box:
- connect to the [Somfy website](https://www.somfy.nl/inloggen) and navigate to the **My Account menu.**
- Find the different available options for your TaHoma box and activate **Developer Mode**.
- Follow instructions as provided by [Somfy](https://github.com/Somfy-Developer/Somfy-TaHoma-Developer-Mode)


Activating this mode will enable a local API on your TaHoma and Connexoon box. Be aware that Somfy will not be able to provide support for usage of this API.

2. Your Somfy box needs to be reachable in your network.

**Option A – Direct IP (no DNS needed):**  
Select **Local IP** in the **Connection** field, fill in the Gateway PIN in the **Gateway PIN** field, and fill in the IP address of your Somfy box in the **Local IP Address** field, for example `192.168.1.100`.  
The plugin will automatically generate and store a token on first start using the PIN and the Somfy web API.
Later starts use the stored token directly; cloud access is only needed again when the token must be generated or reset.

**Option B – PIN with DNS / hosts entry:**  
Select **Local PIN** in the **Connection** field. Enter the Gateway PIN in the **Gateway PIN** field.  
You also need to link your Somfy Box PIN to the Somfy Box IP address in your network:
```
192.168.1.1 1234-1234-1234.local
```
192.168.1.1 is the IP of your Somfy box<br/>
1234-1234-1234 is the PIN number of your Somfy box and don't forget to add .local to the PIN number


### 📦 Install the plugin
1. Go in your Domoticz directory using a command line and open the plugins directory:
 ```cd domoticz/plugins```
2. clone the plugin:
 ```git clone https://github.com/MadPatrick/domoticz_somfy Somfy```
3. Restart Domoticz:
 ```sudo systemctl restart domoticz```

### ⚙️ Configure the Plugin
In the Domoticz UI, navigate to the Hardware page. 
In the hardware dropdown list there will be an entry called "Somfy Tahoma or Connexoon plugin".
Add the hardware to your Domoticz system and fill in the required fields

👉 **Somfy Tahoma or Connexoon plugin**

| **Field** | **Input** |
|--------------|--------------|
| Username | Somfy account login; required for Web mode and when a local token must be generated or reset |
| Password | Somfy account password; required for Web mode and when a local token must be generated or reset |
| Connection | **Web** – via Somfy web server; **Local PIN** – direct connection using Gateway PIN (DNS required); **Local IP** – direct connection using IP address (no DNS required) |
| Gateway PIN | Gateway PIN of your Somfy box (e.g. `1234-1234-1234`). Used in local modes to generate/activate the local API token. |
| Local IP Address | Only for **Local IP** mode: IP address of your Somfy box (e.g. `192.168.1.100`). Leave empty for Web or Local PIN mode. |
| Reset token | `False` by default; set `True` if token errors occur. The reset runs once and removes the older tokens this plugin created (label "Domoticz token") from your Somfy account; tokens of other apps are kept. Set it back to `False` afterwards (setting it to `True` again later starts a new reset) |
| Portnumber | Default `8443` |
| Create 'my' devices | `No` by default; `Yes` adds a push button per screen that moves it to its stored 'my' position (only for screens that support it). Existing screens get the button on the next start; units that already exist are never duplicated. |
| Debug logging | `Off` by default; `On` for verbose logs |


🔧 After saving the configuration, devices are automatically created in **Devices**.
Devices you add to the Somfy box later are created automatically at the next poll. A device you deleted in Domoticz is not created again until the plugin restarts (Setup > Hardware > Update).

If the box or the Somfy cloud cannot be reached when the plugin starts (for example after a power cut, when the box starts later than Domoticz), the plugin keeps running and retries the connection, first after 1 minute and then with longer intervals up to 15 minutes. Only wrong credentials or a missing Gateway PIN/IP stop the plugin until you change the settings. This also applies later on: when the Somfy account rejects the username/password while the plugin creates a new local token, it stops retrying, so the account is not blocked.

> 💡 A **Somfy Connection Status** device is automatically created. It shows the connection type, gateway model, firmware version, and token info. When the box is unreachable it displays the error reason.

## 🧾 config.txt (Advanced configuration)

The plugin supports an optional `config.txt` file for advanced configuration.  
You can change these settings without restarting Domoticz: they are applied after the next daily reload, or right away when you restart the plugin (Setup > Hardware > Update). Without a `config.txt` the defaults from the table below are used.

📁 **Location:**
```
domoticz/plugins/domoticz_somfy/config.txt
```
To start, copy the example that comes with the plugin and change the values you need:
```bash
cp config.txt.example config.txt
```
`config.txt` itself is not part of the repository, so `git pull` never overwrites your settings.

> **Upgrading from 5.5.3 or older:** `config.txt` used to be part of the repository. If you changed it, save a copy before updating, and put it back afterwards:
> ```bash
> cp config.txt ~/somfy-config.txt
> git checkout -- config.txt
> git pull
> cp ~/somfy-config.txt config.txt
> ```
> If you never changed it, `git pull` removes it and the plugin uses the same values as defaults.

🌅 **Sunrise and sunset**

The plugin reads sunrise and sunset from the Domoticz API at `DOMOTICZ_HOST:DOMOTICZ_PORT`. Add that address (usually `127.0.0.1`) to **Trusted Networks** (Setup > Settings), otherwise Domoticz asks for a login, and the plugin uses 06:00 / 22:00 and logs an error.

🔄 **Reloading config.txt**

The plugin loads `config.txt` at startup and reloads it after the calendar day changes.
No Domoticz restart is required, but runtime changes can take until the next daily reload.
Invalid or missing values fall back to default settings.


```
# ---- IP AND PORT OF DOMOTICZ. DON'T FORGET TO ENABLE ACCESS FOR LOCAL NETWORK ----
DOMOTICZ_HOST=127.0.0.1
DOMOTICZ_PORT=8080
# ---- POLLING INTERVALS (in seconds) ----
DAY_INTERVAL=30
NIGHT_INTERVAL=900
# ---- TEMP POLLING SETTINGS (in seconds) ----
TEMP_DELAY=10
TEMP_TIME=60
# ---- REFRESH PARAMETERS FOR SUNSET/REFRESH TIMES ----
SUN_REFRESH_TIME=02:15
# ---- SUNRISE/SUNSET DELAYS (in minutes) ----
SUNRISE_DELAY=30
SUNSET_DELAY=60
```
| Key | Description | Default |
|-----|-------------|---------|
| `DOMOTICZ_HOST` | IP address of your Domoticz server | `127.0.0.1` |
| `DOMOTICZ_PORT` | Port of your Domoticz server | `8080` |
| `DAY_INTERVAL` | Polling interval during the day (in seconds) | `30` |
| `NIGHT_INTERVAL` | Polling interval during the night (in seconds) | `900` |
| `TEMP_DELAY` | Fast-polling interval (in seconds) applied directly after a command | `10` |
| `TEMP_TIME` | Duration (in seconds) the fast-polling stays active after a command | `60` |
| `SUN_REFRESH_TIME` | Time of day to refresh sunrise/sunset data (HH:MM) | `02:15` |
| `SUNRISE_DELAY` | Minutes before sunrise when day mode starts | `30` |
| `SUNSET_DELAY` | Minutes after sunset when night mode starts | `60` |

---
### 🔄 Slider Status in Domoticz
If the slider positions do not match your preferences (Open = 0%, Close = 100%), you can reverse the slider for each device:

1. Edit the device in Domoticz  
2. Check **Reverse Position**  
3. Move the device a few times to calibrate
(To set the position correctly move your devices a few time)

![Domoticz - Devices_613_LightEdit](https://user-images.githubusercontent.com/81873830/206902008-46de4127-313e-4c0a-ba2a-3c729762734a.png)

## 🔄 Update the plugin:
When there is an update of the plugin you can easily do an update by:
```
cd domoticz/plugins/domoticz_somfy
git pull
```
And then either restart Domoticz or update the plugin on the Hardware page.

## ✅ Development checks

Run the regression tests from the plugin directory with:

```bash
python3 -m unittest discover -s tests -v
```

# 📚 References:
- Web API description Tahoma: https://tahomalink.com/enduser-mobile-web/enduserAPI/doc
- local API description somfy box: https://github.com/Somfy-Developer/Somfy-TaHoma-Developer-Mode

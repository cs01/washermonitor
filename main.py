from machine import Pin, Timer, ADC
import network
import urequests
import time
import json
import sys
import machine
import ntptime

# Pin configuration
pin = {
    'sensor_power': Pin(20, Pin.OUT),
    'vibration_sensor': Pin(0, Pin.IN, Pin.PULL_DOWN),
    'voltage_sensor': ADC(Pin(29)),  # VSYS on ADC3 (Pin 29) for Pico
    'led': Pin("LED", Pin.OUT)
}

# State variables
state = {
    'state': "IDLE",
    'vibration_detected': False,
    'last_vibration_time': None
}

# Data tracking
data = {
    'wash_cycles': 0,
    'weekly_cycles': 0,
    'last_sunday': None
}

# Hardcoded configuration
try:
    with open("config.json", "r") as f:
        config = json.load(f)
        SSID = config.get("ssid")
        PASSWORD = config.get("password")
        URL = config.get("ntfy_url")
    if not all([SSID, PASSWORD, URL]):
        raise ValueError("Missing configuration parameters")
except Exception as e:
    print(f"Error: Failed to load config.json or missing required parameters (ssid, password, ntfy_url): {e}", file=sys.stderr)
    pin['led'].on()
    sys.exit(1)

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

def connect_wifi():
    print("Connecting to WiFi...", file=sys.stderr)
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    wlan.connect(SSID, PASSWORD)
    for _ in range(10):
        if wlan.status() >= 3:
            print("WiFi connected", file=sys.stderr)
            pin['led'].off()
            return True
        time.sleep(1)
    print("WiFi connection failed", file=sys.stderr)
    pin['led'].on()
    return False

def sync_time():
    print("Syncing time with NTP...", file=sys.stderr)
    ntptime.host = "time.google.com"
    for attempt in range(3):
        try:
            ntptime.settime()
            print("Time synced", file=sys.stderr)
            return True
        except Exception as e:
            print(f"NTP sync attempt {attempt+1} failed: {e}", file=sys.stderr)
            time.sleep(2)
    print("NTP sync failed", file=sys.stderr)
    pin['led'].on()
    return False

def send_post(message):
    if not wlan_sta.isconnected():
        if not connect_wifi():
            return False
    try:
        print(f"Sending POST: {message}", file=sys.stderr)
        response = urequests.post(URL, data=message, headers={"Content-Type": "text/plain", "Title": "Washer Monitor"})
        response.close()
        print("POST successful", file=sys.stderr)
        pin['led'].off()
        return True
    except:
        print("POST failed", file=sys.stderr)
        pin['led'].on()
        return False

def check_vibration():
    print("Checking vibration for up to 10 seconds...", file=sys.stderr)
    pin['sensor_power'].on()
    vib_detected = False
    for _ in range(10):
        vib = pin['vibration_sensor'].value()
        print(f"Vibration sensor value: {vib}", file=sys.stderr)
        if vib == 1:
            vib_detected = True
            print("Vibration detected!", file=sys.stderr)
            break
        time.sleep(1)
    pin['sensor_power'].off()
    return vib_detected

def read_voltage():
    raw = pin['voltage_sensor'].read_u16()
    voltage = (raw / 65535) * 3.3 * 3  # Convert 16-bit ADC to VSYS voltage (0-3.3V * 3 for divider)
    return voltage

def get_timestamp():
    t = time.localtime()
    hour12 = (t[3] - 7) % 12 or 12
    am_pm = "AM" if (t[3] - 7) % 24 < 12 else "PM"
    return f"{hour12}:{t[4]:02d} {am_pm} on {MONTHS[t[1]-1]} {t[2]}, {t[0]}"

def is_sunday_morning():
    t = time.localtime()
    return t[6] == 6 and (t[3] - 7) % 24 == 8  # Sunday (6) at 8 AM PDT

def send_weekly_summary():
    global data
    t = time.localtime()
    current_sunday = (t[0], t[1], t[2])
    if data['last_sunday'] != current_sunday:
        voltage = read_voltage()
        message = f"Weekly Summary: {data['weekly_cycles']} wash cycles completed last week. Voltage: {voltage:.2f}V."
        send_post(message)
        data['weekly_cycles'] = 0
        data['last_sunday'] = current_sunday

def state_machine(t):
    global state, data
    if not wlan_sta.isconnected():
        connect_wifi()
    sync_time()
    
    t = time.localtime()
    hour = (t[3] - 7) % 24
    if 22 <= hour or hour < 8:
        print("Night mode: Sleeping until 8 AM PDT", file=sys.stderr)
        sleep_until_morning()
        return

    if is_sunday_morning():
        send_weekly_summary()
    
    timestamp = get_timestamp()
    
    if state['state'] == "IDLE":
        vib_detected = check_vibration()
        if vib_detected and not state['vibration_detected']:
            state['state'] = "VIBRATING"
            state['vibration_detected'] = True
            state['last_vibration_time'] = timestamp
            send_post(f"Washer/dryer started vibrating at {timestamp}")
            periodic_timer.init(period=60000, mode=Timer.PERIODIC, callback=state_machine)
        else:
            periodic_timer.init(period=300000, mode=Timer.PERIODIC, callback=state_machine)
    
    elif state['state'] == "VIBRATING":
        vib_detected = check_vibration()
        if not vib_detected and state['vibration_detected']:
            state['state'] = "IDLE"
            state['vibration_detected'] = False
            data['wash_cycles'] += 1
            data['weekly_cycles'] += 1
            voltage = read_voltage()
            message = f"Washer/dryer cycle done at {timestamp}. Last vibration at {state['last_vibration_time']}. Voltage: {voltage:.2f}V."
            send_post(message)
            periodic_timer.init(period=300000, mode=Timer.PERIODIC, callback=state_machine)
    
    wlan_sta.disconnect()
    wlan_sta.active(False)

def sleep_until_morning():
    t = time.localtime()
    hour, minute, second = (t[3] - 7) % 24, t[4], t[5]
    seconds_until_8am = ((8 - hour) % 24 * 3600) - (minute * 60) - second
    if seconds_until_8am < 300:
        seconds_until_8am += 24 * 3600
    print(f"Total sleep time: {seconds_until_8am} seconds", file=sys.stderr)
    wlan_sta.disconnect()
    wlan_sta.active(False)
    max_sleep = 3600
    while seconds_until_8am > 0:
        sleep_duration = min(seconds_until_8am, max_sleep)
        print(f"Light sleeping for {sleep_duration} seconds", file=sys.stderr)
        machine.lightsleep(sleep_duration * 1000)
        seconds_until_8am -= sleep_duration
    if is_sunday_morning():
        connect_wifi()
        send_weekly_summary()

# Setup
pin['led'].off()
periodic_timer = Timer()
wlan_sta = network.WLAN(network.STA_IF)
if not connect_wifi():
    print("Error: WiFi connection required to start", file=sys.stderr)
    pin['led'].on()
    sys.exit(1)
if not sync_time():
    print("Error: Time sync required to start", file=sys.stderr)
    pin['led'].on()
    sys.exit(1)
t = time.localtime()
if t[0] <= 2021:
    print("Error: Invalid time, sync failed", file=sys.stderr)
    pin['led'].on()
    sys.exit(1)
timestamp = get_timestamp()
voltage = read_voltage()
send_post(f"Washer Monitor powered on at {timestamp}, voltage is {voltage}V")

# Initial check
if 22 <= (t[3] - 7) % 24 or (t[3] - 7) % 24 < 8:
    sleep_until_morning()
else:
    state_machine(None)
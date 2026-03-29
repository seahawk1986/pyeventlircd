import asyncio
import os
import pyudev
import yaml
import time
import logging
from argparse import ArgumentParser
from typing import Dict, List, Optional, Literal, Union
from pydantic import BaseModel, Field, ValidationError
from evdev import InputDevice, ecodes, categorize

# --- KONFIGURATION ---
MAP_DIR = "/etc/pyeventlirc/maps/"
DEFAULT_LIRC_SOCKET = "/var/run/lirc/lircd"

parser = ArgumentParser(prog="pyeventlircd", description="read events from input devices and output them on a lircd-compatible socket")
parser.add_argument("-s", "--lirc-socket", default=DEFAULT_LIRC_SOCKET, help="path of the lirc-compatible socket to create")
parser.add_argument("-l", "--loglevel", default='WARNING',
    choices=logging.getLevelNamesMapping().keys(), help="set loglevel (default: DEBUG)")

args = parser.parse_args()
LIRC_SOCKET = args.lirc_socket

logging.basicConfig(level=args.loglevel.upper(), format='%(asctime)s {%(pathname)s:%(lineno)d} [%(levelname)s] %(message)s')
logger = logging.getLogger("PyEventLirc")

# --- PYDANTIC MODELLE ---

class FilterConfig(BaseModel):
    type: Literal["none", "ignore_all", "time_gap", "count_offset", "pattern"] = "none"
    value: float = 0.0
    skip: int = 0

class KeyDefinition(BaseModel):
    target: Optional[str] = None
    filters: List[FilterConfig] = Field(default_factory=list)

class DeviceMap(BaseModel):
    name: str = "GENERIC_REMOTE"
    modifiers: List[str] = Field(default_factory=list)
    keys: Dict[str, KeyDefinition] = Field(default_factory=dict)

    @property
    def default_filters(self) -> List[FilterConfig]:
        if "default" in self.keys:
            return self.keys["default"].filters
        return [FilterConfig(type="none")]

# --- LOGIK-KLASSEN ---

class LircServer:
    def __init__(self):
        self.clients = set()

    async def handle_client(self, reader, writer):
        addr = writer.get_extra_info('peername')
        logger.info(f"LIRC-Client verbunden: {addr}")
        self.clients.add(writer)
        try:
            while await reader.read(1024): pass
        except Exception: pass
        finally:
            logger.info(f"LIRC-Client getrennt: {addr}")
            self.clients.discard(writer)
            writer.close()

    async def broadcast(self, remote: str, key: str, repeat: int = 0):
        msg = f"0000000000000001 {repeat:02x} {key} {remote}\n"
        for client in list(self.clients):
            try:
                client.write(msg.encode())
                await client.drain()
            except Exception:
                self.clients.discard(client)

class DeviceWorker:
    def __init__(self, node: str, map_filename: str, lirc_server: LircServer):
        self.node = node
        self.map_path = os.path.join(MAP_DIR, map_filename)
        self.lirc = lirc_server
        self.config: Optional[DeviceMap] = None

    def load_config(self) -> bool:
        try:
            with open(self.map_path, 'r', encoding='utf-8') as f:
                raw = yaml.safe_load(f) or {}
                self.config = DeviceMap.model_validate(raw)
                return True
        except Exception as e:
            logger.error(f"Fehler in {self.map_path}: {e}")
            return False

    async def run(self):
        if not self.load_config(): return
        
        mod_state = {m: False for m in self.config.modifiers}
        last_time, rep_count = {}, {}

        try:
            dev = InputDevice(self.node)
            dev.grab()
            logger.info(f"Worker gestartet: {self.node} ({self.config.name})")
            
            async for event in dev.async_read_loop():
                if event.type != ecodes.EV_KEY: continue
                data = categorize(event)
                raw_keycode = data.keycode
                
                # tuple handling (Hama MCE / KEY_MIN_INTERESTING)
                if isinstance(raw_keycode, tuple):
                    keys = [k for k in raw_keycode if k != 'KEY_MIN_INTERESTING']
                    key = keys[0] if keys else raw_keycode[0]
                else:
                    key = raw_keycode
                
                # modifier logic & exclusion of modifier keys from being sent
                if key in mod_state:
                    mod_state[key] = (data.keystate != 0)
                    continue # Modifier senden selbst nie Events

                # process key name
                prefix = "".join([m.replace('KEY_','').replace('LEFT','').replace('RIGHT','') + "_" 
                                 for m, v in mod_state.items() if v])
                raw_name = f"{prefix}{key}"
                
                # key lookup: exact name (with prefix) -> base name -> default
                k_def = self.config.keys.get(raw_name) or self.config.keys.get(key)
                filters = k_def.filters if (k_def and k_def.filters) else self.config.default_filters
                
                should_send = False
                if data.keystate == 1: # PRESS
                    should_send = True
                    rep_count[key] = 0
                    last_time[key] = time.time()
                
                elif data.keystate == 2: # REPEAT
                    now = time.time()
                    passed = True
                    
                    current_rep = rep_count.get(key, 0) + 1
                    rep_count[key] = current_rep
                    
                    for f in filters:
                        if f.type == "ignore_all":
                            passed = False; break
                        elif f.type == "count_offset":
                            if rep_count[key] <= f.value: passed = False
                        elif f.type == "time_gap":
                            if now - last_time.get(key, 0) < f.value: passed = False
                        elif f.type == "pattern":
                            # Modulo-Logik: Nur wenn Rest 0 ist, darf es durch.
                            # f.value = 3 -> jedes 3. Event (3, 6, 9...)
                            if f.value > 0 and (current_rep % int(f.value)) != 0:
                                passed = False   
                    if passed:
                        should_send = True
                        last_time[key] = now

                elif data.keystate == 0: # RELEASE
                    rep_count.pop(key, None)
                    last_time.pop(key, None)

                if should_send:
                    final_key = k_def.target if (k_def and k_def.target) else raw_name
                    logger.debug(f"Sending: {final_key} (Source: {raw_name})")
                    await self.lirc.broadcast(self.config.name, final_key, repeat=(1 if data.keystate == 2 else 0))

        except (OSError, FileNotFoundError):
            logger.info(f"Gerät {self.node} entfernt.")
        except asyncio.CancelledError:
            pass
        finally:
            try: dev.ungrab()
            except: pass

class DeviceManager:
    def __init__(self, lirc_server: LircServer):
        self.lirc = lirc_server
        self.tasks = {}

    def handle_event(self, action, device):
        node = device.device_node
        if not node: return
        
        if action == 'add' and device.get('pyeventlircd_enable') == 'true':
            if node not in self.tasks or self.tasks[node].done():
                map_file = device.get('pyeventlircd_evmap')
                if not map_file: return
                worker = DeviceWorker(node, map_file, self.lirc)
                task = asyncio.create_task(worker.run())
                task.add_done_callback(lambda t: self.tasks.pop(node, None))
                self.tasks[node] = task
        elif action == 'remove' and node in self.tasks:
            self.tasks[node].cancel()

async def main():
    loop = asyncio.get_running_loop()
    lirc = LircServer()
    manager = DeviceManager(lirc)
    
    context = pyudev.Context()
    monitor = pyudev.Monitor.from_netlink(context)
    monitor.filter_by(subsystem='input')
    
    def observer_callback(device):
        loop.call_soon_threadsafe(manager.handle_event, device.action, device)

    observer = pyudev.MonitorObserver(monitor, callback=observer_callback)
    observer.start()

    for dev in context.list_devices(subsystem='input'):
        manager.handle_event('add', dev)

    if os.path.exists(LIRC_SOCKET): os.remove(LIRC_SOCKET)
    server = await asyncio.start_unix_server(lirc.handle_client, path=LIRC_SOCKET)
    os.chmod(LIRC_SOCKET, 0o666)
    
    async with server:
        await server.serve_forever()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass


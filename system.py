import sys
import os
import re
import traceback
import time
import logging
import asyncio
import aiofiles
import colorlog
import httpx
import ujson as json
import vdf
import base64
import zlib
import struct
import pygob
import collections
import hashlib
import hmac
import shutil
import subprocess
from typing import Any
from pathlib import Path
from colorama import init, Fore, Back, Style
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305, AESGCM

init()
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

lock = asyncio.Lock()
client = httpx.AsyncClient(trust_env=True, verify=False)

DEPOTDOWNLOADER = "DepotDownloadermod.exe"
DEPOTDOWNLOADER_ARGS = "-max-downloads 16 -verify-all"

MANIFESTHUB_DOMAIN = "manifesthub2.filegear-sg.me"
MANIFESTHUB_WEB_URL = f"https://{MANIFESTHUB_DOMAIN}/"
MANIFESTHUB_API_URL = f"https://api.{MANIFESTHUB_DOMAIN}/manifest"

DEFAULT_CONFIG = {
    "Github_Personal_Token": "",
    "Custom_Steam_Path": "",
    "QA1": "Tip: Github_Personal_Token can be found at the bottom of Github settings under Developer options, see the tutorial for details",
    "Tutorial": "https://ikunshare.com/Onekey_tutorial"
}

LOG_FORMAT = '%(log_color)s%(message)s'
LOG_COLORS = {
    'INFO': 'cyan',
    'WARNING': 'yellow',
    'ERROR': 'red',
    'CRITICAL': 'purple',
}


def init_log(level=logging.DEBUG) -> logging.Logger:
    """ Initialize the logging module """
    logger = logging.getLogger('DepotDownloaderMod')
    logger.setLevel(level)

    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(level)

    fmt = colorlog.ColoredFormatter(LOG_FORMAT, log_colors=LOG_COLORS)
    stream_handler.setFormatter(fmt)

    if not logger.handlers:
        logger.addHandler(stream_handler)

    return logger


log = init_log()


def sanitize_folder_name(name: str) -> str:
    """Remove characters that are invalid in Windows folder names"""
    name = re.sub(r'[<>:"/\\|?*]', '', name)
    name = name.strip().rstrip('.')
    return name or "Unknown_Game"


def init():
    """ Output initialization information """
    banner_lines = [
        "  _____   __   _   _____   _   _    _____  __    __ ",
        " /  _  \\ |  \\ | | | ____| | | / /  | ____| \\ \\  / /",
        " | | | | |   \\| | | |__   | |/ /   | |__    \\ \\/ /",
        " | | | | | |\\   | |  __|  | |\\ \\   |  __|    \\  / ",
        " | |_| | | | \\  | | |___  | | \\ \\  | |___    / /",
        " \\_____/ |_|  \\_| |_____| |_|  \\_\\ |_____|  /_/",
    ]
    for line in banner_lines:
        log.info(line)

    log.info('Automatic Steam Files Fetcher')
    log.info('Original author: ikun0014  |  Modified by: oureveryday')
    log.info('Simplified & Improved with Vibecoding by Navroza')
    log.warning('This project uses the GNU General Public License v3 open source license')


def stack_error(exception: Exception) -> str:
    """ Handle error stack """
    stack_trace = traceback.format_exception(
        type(exception), exception, exception.__traceback__)
    return ''.join(stack_trace)


async def gen_config_file():
    """ Generate configuration file """
    try:
        async with aiofiles.open("./config.json", mode="w", encoding="utf-8") as f:
            await f.write(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False, escape_forward_slashes=False))

        log.info('First start or config reset. Please fill config.json and restart.')
    except KeyboardInterrupt:
        log.info("Program has exited")
    except Exception as e:
        log.error(f'Configuration file generation failed: {stack_error(e)}')


async def load_config():
    """ Load configuration file """
    if not os.path.exists('./config.json'):
        await gen_config_file()
        os.system('pause')
        sys.exit()

    try:
        async with aiofiles.open("./config.json", mode="r", encoding="utf-8") as f:
            config = json.loads(await f.read())
            return config
    except KeyboardInterrupt:
        log.info("Program has exited")
    except Exception as e:
        log.error(f"Configuration file loading failed: {stack_error(e)}, resetting...")
        os.remove("./config.json")
        await gen_config_file()
        os.system('pause')
        sys.exit()

config = asyncio.run(load_config())


async def get_game_name(app_id: str) -> str:
    """Fetch game name from Steam Store API"""
    try:
        url = f"https://store.steampowered.com/api/appdetails?appids={app_id}&l=english"
        r = await client.get(url, timeout=15)
        data = r.json()
        if data.get(str(app_id), {}).get("success"):
            name = data[str(app_id)]["data"]["name"]
            log.info(f"Game name: {name}")
            return sanitize_folder_name(name)
    except Exception as e:
        log.warning(f"Could not fetch game name: {e}")
    return f"App_{app_id}"


async def check_github_api_rate_limit(headers):
    """ Check Github request count """
    if headers is not None:
        log.info("You have configured Github Token")

    url = 'https://api.github.com/rate_limit'
    try:
        r = await client.get(url, headers=headers)
        r_json = r.json()
        if r.status_code == 200:
            rate_limit = r_json.get('rate', {})
            remaining_requests = rate_limit.get('remaining', 0)
            reset_time = rate_limit.get('reset', 0)
            reset_time_formatted = time.strftime(
                '%Y-%m-%d %H:%M:%S', time.localtime(reset_time))
            log.info(f'Remaining request count: {remaining_requests}')
            if remaining_requests == 0:
                log.warning(f'GitHub API rate limit exhausted, resets at {reset_time_formatted}')
        else:
            log.error('Github request count check failed')
    except Exception:
        pass  # Non-critical


async def checkcn() -> bool:
    try:
        req = await client.get('https://mips.kugou.com/check/iscn?&format=json')
        body = req.json()
        scn = bool(body['flag'])
        if not scn:
            log.info(f"Outside mainland China ({body.get('country', 'Unknown')}), using official GitHub CDN")
            os.environ['IS_CN'] = 'no'
            return False
        else:
            os.environ['IS_CN'] = 'yes'
            return True
    except Exception:
        os.environ['IS_CN'] = 'yes'
        return False


def csharp_gzip(b64_string):
    compressed_data = base64.b64decode(b64_string)
    if len(compressed_data) <= 18:
        raise ValueError("Data too short to be gzip format")
    decompressor = zlib.decompressobj(-zlib.MAX_WBITS)
    decompressed_data = decompressor.decompress(compressed_data[10:])
    decompressed_data += decompressor.flush()
    return decompressed_data.decode('utf-8')


KEY = bytes.fromhex("9a2eccf7d2f2807416c84f81f986816b1fd493247bfeb2b093b5b475a6a5f9b5")
CHACHA = ChaCha20Poly1305(KEY)


def decrypt_ks_string(val: str) -> str:
    if not val.startswith("shiki~"):
        return val
    enc = val[6:]
    pad = (4 - len(enc) % 4) % 4
    try:
        raw = base64.urlsafe_b64decode(enc + "=" * pad)
        nonce, ct = raw[:12], raw[12:]
        return CHACHA.decrypt(nonce, ct, None).decode("utf-8")
    except Exception:
        return val


def decrypt_ks_text(text: str) -> str:
    text = re.sub(
        r'shiki~[A-Za-z0-9_\-]+',
        lambda m: decrypt_ks_string(m.group(0)),
        text
    )
    return text


# ShikiLuaQwQ constants
QWQ_RAW_GITHUB_ROOT = "https://raw.githubusercontent.com"
QWQ_REPO_OWNER = "ShikieikiC"
QWQ_REPO_NAME = "ShikiLuaQwQ"
QWQ_BRANCH = "main"
QWQ_ROOT_DIR = "QwQ"

QWQ_BUCKET_KEY = "SHIKIEIKISUKI"
QWQ_BUCKET_PREFIX = "SHIKI"
QWQ_BUCKET_SUFFIX = "KAWAII"
QWQ_BUCKET_COUNT = 400
QWQ_BUCKET_HASH_LEN = 16

QWQ_FILENAME_CRYPTO_KEY = "6325179eccb19fe387dcb64b85058d30a1b388dbe684eb1d79cb43e74bd6e931"
QWQ_CONTENT_CRYPTO_KEY = "9f8a4fb9bd3322ee1eb83bb316a868918327fdd81b219a10a923b57dcf58f03e"

QWQ_MAGIC = b"KSL3"
QWQ_VERSION = b"\x01"
QWQ_NONCE_SIZE = 12


def get_qwq_bucket_name(app_id: int | str) -> str:
    norm_id = str(app_id).strip()
    h1 = hashlib.sha256((QWQ_BUCKET_KEY + norm_id).encode("utf-8")).digest()
    bucket_idx = int.from_bytes(h1[:8], "big") % QWQ_BUCKET_COUNT
    h2 = hashlib.sha256((QWQ_BUCKET_KEY + f"bucket:{bucket_idx}").encode("utf-8")).hexdigest()
    return f"{QWQ_BUCKET_PREFIX}{h2[:QWQ_BUCKET_HASH_LEN]}{QWQ_BUCKET_SUFFIX}"


def get_qwq_encrypted_file_name(app_id: int | str, bucket_name: str = None) -> str:
    norm_id = str(app_id).strip()
    if bucket_name is None:
        bucket_name = get_qwq_bucket_name(norm_id)

    name_key = hmac.new(
        bytes.fromhex(QWQ_FILENAME_CRYPTO_KEY),
        b"KSL3-NAME\x00" + bucket_name.strip().encode("utf-8"),
        hashlib.sha256
    ).digest()

    nonce = hmac.new(name_key, norm_id.encode("utf-8"), hashlib.sha256).digest()[:12]
    aesgcm = AESGCM(name_key)
    ciphertext = aesgcm.encrypt(nonce, norm_id.encode("utf-8"), None)

    payload = nonce + ciphertext
    encoded = base64.urlsafe_b64encode(payload).decode("utf-8").rstrip("=")
    return f"{encoded}.qwq"


def decrypt_qwq_payload(payload: bytes, bucket_name: str, encrypted_name: str) -> str:
    header = QWQ_MAGIC + QWQ_VERSION
    if not payload.startswith(header):
        raise ValueError(f"Invalid file header! Expected {header}, got {payload[:5]}")

    offset = len(header)
    nonce = payload[offset: offset + QWQ_NONCE_SIZE]
    ciphertext = payload[offset + QWQ_NONCE_SIZE:]

    path_context = f"{bucket_name}/{encrypted_name}".encode("utf-8")
    content_key = hmac.new(
        bytes.fromhex(QWQ_CONTENT_CRYPTO_KEY),
        b"KSL3-CONTENT\x00" + path_context,
        hashlib.sha256
    ).digest()

    associated_data = QWQ_MAGIC + QWQ_VERSION + b"\x00" + path_context
    cipher = ChaCha20Poly1305(content_key)
    decrypted_bytes = cipher.decrypt(nonce, ciphertext, associated_data)

    text = decrypted_bytes.decode("utf-8", errors="ignore")
    text = text.lstrip("\ufeff").strip()
    return decrypt_ks_text(text)


def decrypt_qwq_file(file_path: str, bucket_name: str = None, app_id: str = None) -> str:
    filename = os.path.basename(file_path)
    if bucket_name is None and app_id is not None:
        bucket_name = get_qwq_bucket_name(app_id)
    with open(file_path, "rb") as f:
        payload = f.read()
    return decrypt_qwq_payload(payload, bucket_name, filename)


async def get(sha: str, path: str, repo: str):
    if os.environ.get('IS_CN') == 'yes':
        url_list = [
            f'https://jsdelivr.pai233.top/gh/{repo}@{sha}/{path}',
            f'https://cdn.jsdmirror.com/gh/{repo}@{sha}/{path}',
            f'https://raw.gitmirror.com/{repo}/{sha}/{path}',
            f'https://raw.dgithub.xyz/{repo}/{sha}/{path}',
            f'https://gh.akass.cn/{repo}/{sha}/{path}'
        ]
    else:
        url_list = [
            f'https://raw.githubusercontent.com/{repo}/{sha}/{path}'
        ]
    retry = 3
    while retry > 0:
        for url in url_list:
            try:
                r = await client.get(url, timeout=30)
                if r.status_code == 200:
                    return r.read()
            except Exception:
                pass
        retry -= 1
    raise Exception(f'Unable to download: {path}')


async def get_manifest(app_id: str, sha: str, path: str, repo: str) -> list:
    collected_depots = []
    depot_cache_path = Path(os.getcwd())
    try:
        if path.endswith('.manifest'):
            save_path = depot_cache_path / path
            if save_path.exists():
                log.warning(f'Manifest already exists: {save_path}')
                return collected_depots
            content = await get(sha, path, repo)
            log.info(f'Manifest downloaded successfully: {path}')
            async with aiofiles.open(save_path, 'wb') as f:
                await f.write(content)
        elif path == 'Key.vdf' or path == 'key.vdf':
            content = await get(sha, path, repo)
            log.info(f'Key downloaded successfully: {path}')
            depots_config = vdf.loads(content.decode('utf-8'))
            if depots_config:
                async with aiofiles.open(depot_cache_path / f"{app_id}.key", 'w', encoding="utf-8") as f:
                    for depot_id, depot_info in depots_config['depots'].items():
                        if repo == 'sean-who/ManifestAutoUpdate':
                            decryptedkey = await xor_decrypt(b"Scalping dogs, I'll fuck you", bytearray.fromhex(depot_info["DecryptionKey"]))
                            await f.write(f'{depot_id};{decryptedkey.decode("utf-8")}\n')
                        else:
                            await f.write(f'{depot_id};{depot_info["DecryptionKey"]}\n')
    except Exception as e:
        log.error(f'Processing failed: {path} - {stack_error(e)}')
        raise
    return collected_depots


async def get_data(app_id: str, path: str, repo: str) -> list:
    AppInfo = collections.namedtuple('AppInfo', ['Appid', 'Licenses', 'App', 'Depots', 'EncryptedAppTicket', 'AppOwnershipTicket', 'unknown', 'GameConnectAuthTicket'])
    collected_depots = []
    depot_cache_path = Path(os.getcwd())
    try:
        content = await get('main', path, repo)
        content_dec = await symmetric_decrypt(b" s  t  e  a  m  ", content)
        content_dec = await xor_decrypt(b"hail", content_dec)
        content_gob = pygob.load_all(bytes(content_dec))
        app_info = AppInfo._make(*content_gob)
        keyfile = await aiofiles.open(depot_cache_path / f"{app_id}.key", 'w', encoding="utf-8")
        for depot in app_info.Depots:
            filename = f"{depot.Id}_{depot.Manifests.Id}.manifest"
            save_path = depot_cache_path / filename
            if not save_path.exists():
                async with aiofiles.open(save_path, 'wb') as f:
                    await f.write(depot.Manifests.Data)
            await keyfile.write(f'{depot.Id};{depot.Decryptkey.hex()}\n')
            collected_depots.append(filename)
        keyfile.close()
    except Exception as e:
        log.error(f'Processing failed: {path} - {stack_error(e)}')
        raise
    return collected_depots


async def get_data_local(app_id: str) -> list:
    collected_depots = []
    depot_cache_path = Path(os.getcwd())
    try:
        lua_file_path = depot_cache_path / f"{app_id}.lua"
        st_file_path = depot_cache_path / f"{app_id}.st"
        ks_file_path = depot_cache_path / f"{app_id}.ks"
        qwq_file_path = depot_cache_path / f"{app_id}.qwq"

        if not any([lua_file_path.exists(), st_file_path.exists(), ks_file_path.exists(), qwq_file_path.exists()]):
            raise FileNotFoundError

        contents = []
        if lua_file_path.exists():
            async with aiofiles.open(lua_file_path, 'r', encoding="utf-8", errors="ignore") as f:
                contents.append(await f.read())

        if ks_file_path.exists():
            async with aiofiles.open(ks_file_path, 'r', encoding="utf-8", errors="ignore") as f:
                contents.append(await f.read())

        if qwq_file_path.exists():
            async with aiofiles.open(qwq_file_path, 'rb') as f:
                qwq_bytes = await f.read()
            bucket = get_qwq_bucket_name(app_id)
            enc_name = get_qwq_encrypted_file_name(app_id, bucket)
            try:
                contents.append(decrypt_qwq_payload(qwq_bytes, bucket, enc_name))
            except Exception:
                contents.append(decrypt_qwq_payload(qwq_bytes, bucket, qwq_file_path.name))

        if st_file_path.exists():
            async with aiofiles.open(st_file_path, 'rb') as f:
                st_bytes = await f.read()
            header = st_bytes[:12]
            xorkey, size, xorkeyverify = struct.unpack('III', header)
            xorkey ^= 0xFFFEA4C8
            xorkey &= 0xFF
            data = bytearray(st_bytes[12:12 + size])
            for i in range(len(data)):
                data[i] = data[i] ^ xorkey
            decompressed_data = zlib.decompress(data)
            contents.append(decompressed_data[512:].decode('utf-8', errors="ignore"))

        content = "\n".join(contents)
        content = decrypt_ks_text(content)

        async with aiofiles.open(depot_cache_path / f"{app_id}.key", 'w', encoding="utf-8") as keyfile:
            addappid_pattern = re.compile(
                r'(?:addappid|addtoken)\s*\(\s*(\d+)\s*(?:,\s*\d+\s*,\s*["\']([0-9a-zA-Z]+)["\']\s*)?\)',
                re.IGNORECASE)
            setmanifestid_pattern = re.compile(
                r'set[Mm]anifest[iI]d\s*\(\s*(\d+)\s*,\s*["\']?(\d+)["\']?(?:\s*,\s*["\']?(\d+)["\']?)?\s*\)')

            for match in addappid_pattern.finditer(content):
                depot_id = match.group(1)
                decrypt_key = match.group(2) if match.group(2) else None
                if decrypt_key:
                    log.info(f'Parsed addappid/addtoken: depot_id={depot_id}')
                    await keyfile.write(f'{depot_id};{decrypt_key}\n')

        seen_manifests = set()
        for match in setmanifestid_pattern.finditer(content):
            depot_id = match.group(1)
            manifest_id = match.group(2)
            filename = f"{depot_id}_{manifest_id}.manifest"
            if filename not in seen_manifests:
                seen_manifests.add(filename)
                collected_depots.append(filename)

    except Exception as e:
        log.error(f'Processing failed: {stack_error(e)}')
        raise
    return collected_depots


async def check_and_download_missing_manifests(manifests: list):
    """Check if manifest files exist, download missing ones if needed"""
    depot_cache_path = Path(os.getcwd())
    missing_manifests = []

    for manifest in manifests:
        m_name = Path(manifest).name
        m_path = depot_cache_path / m_name
        if not m_path.exists():
            name = m_path.stem
            parts = name.split('_')
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                missing_manifests.append((parts[0], parts[1], m_name, m_path))

    if not missing_manifests:
        log.info("All manifest files already exist.")
        return

    log.warning(f"Detected {len(missing_manifests)} missing manifest files.")
    # Auto-skip interactive download for fully automatic mode
    log.info("Skipping interactive manifest download (automatic mode).")


async def organize_files(app_id: str, game_name: str, manifests: list) -> Path:
    """Move keys + manifests into DepotKeysManifestFiles/<Game Name>/ and return the folder path"""
    target_dir = Path("DepotKeysManifestFiles") / game_name
    target_dir.mkdir(parents=True, exist_ok=True)

    # Move key file
    key_file = Path(f"{app_id}.key")
    if key_file.exists():
        dest = target_dir / key_file.name
        if dest.exists():
            dest.unlink()
        shutil.move(str(key_file), str(dest))
        log.info(f"Moved key → {dest}")

    # Move manifests
    for manifest in manifests:
        m_path = Path(manifest)
        if m_path.exists():
            dest = target_dir / m_path.name
            if dest.exists():
                dest.unlink()
            shutil.move(str(m_path), str(dest))
            log.info(f"Moved manifest → {dest}")

    return target_dir


async def depotdownloadermod_add(app_id: str, manifests: list, game_name: str) -> bool:
    async with lock:
        log.info(f'Preparing download for: {app_id}')
        try:
            # Organize files first (moves them out of main folder)
            keys_dir = await organize_files(app_id, game_name, manifests)

            output_dir = Path("Fetched") / game_name
            output_dir.mkdir(parents=True, exist_ok=True)

            # Clear the console before starting the real download
            os.system('cls' if os.name == 'nt' else 'clear')

            print(f"\n{Fore.CYAN}{'='*60}")
            print(f"{Fore.GREEN}Downloading: {Style.BRIGHT}{game_name}")
            print(f"{Fore.CYAN}AppID: {app_id}")
            print(f"{Fore.CYAN}Output folder: {Style.BRIGHT}{output_dir}")
            print(f"{Fore.CYAN}{'='*60}{Style.RESET_ALL}\n")

            success = True

            for manifest in manifests:
                depot_id = manifest[0:manifest.find('_')]
                manifest_id = manifest[manifest.find('_') + 1:manifest.find('.')]
                
                manifest_path = keys_dir / Path(manifest).name
                key_path = keys_dir / f"{app_id}.key"

                cmd = (
                    f'{DEPOTDOWNLOADER} -app {app_id} -depot {depot_id} '
                    f'-manifest {manifest_id} -manifestfile "{manifest_path}" '
                    f'-depotkeys "{key_path}" -dir "{output_dir}" {DEPOTDOWNLOADER_ARGS}'
                )

                # Run DepotDownloader and show its live output
                process = await asyncio.create_subprocess_shell(
                    cmd,
                    stdout=None,      # Show progress live
                    stderr=None
                )
                await process.wait()

                if process.returncode != 0:
                    success = False
                    print(f"\n{Fore.YELLOW}Warning: DepotDownloader returned code {process.returncode}{Style.RESET_ALL}")

            # Final message
            print(f"\n{Fore.CYAN}{'='*60}")
            if success:
                print(f"{Fore.GREEN}{Style.BRIGHT}✓ Download completed successfully!")
                print(f"{Fore.GREEN}Game is located in: {Style.BRIGHT}{output_dir.resolve()}")
            else:
                print(f"{Fore.YELLOW}Download finished with some warnings.")
                print(f"{Fore.YELLOW}Files are in: {Style.BRIGHT}{output_dir.resolve()}")
            print(f"{Fore.CYAN}{'='*60}{Style.RESET_ALL}\n")

            return True

        except Exception as e:
            log.error(f'An error occurred: {e}')
            return False

async def fetch_info(url, headers) -> str | None:
    try:
        r = await client.get(url, headers=headers)
        return r.json()
    except Exception:
        return None


async def symmetric_decrypt(key, ciphertext):
    try:
        iv = ciphertext[:AES.block_size]
        data = ciphertext[AES.block_size:]
        cipher_ecb = AES.new(key, AES.MODE_ECB)
        iv = cipher_ecb.decrypt(iv)
        cipher_cbc = AES.new(key, AES.MODE_CBC, iv)
        decrypted = cipher_cbc.decrypt(data)
        return unpad(decrypted, AES.block_size)
    except Exception as e:
        log.error(f'Decryption failed: {stack_error(e)}')
        return None


async def xor_decrypt(key, ciphertext):
    try:
        decrypted = bytearray(len(ciphertext))
        for i in range(len(ciphertext)):
            decrypted[i] = ciphertext[i] ^ key[i % len(key)]
        return bytes(decrypted)
    except Exception as e:
        log.error(f'Decryption failed: {stack_error(e)}')
        return None


async def printedwaste_download(app_id: str) -> bool:
    url = f"https://api.printedwaste.com/gfk/download/{app_id}"
    headers = {"Authorization": "Bearer dGhpc19pcyBhX3JhbmRvbV90b2tlbg=="}
    depot_cache_path = Path(os.getcwd())
    try:
        r = await client.get(url, headers=headers, timeout=60)
        r.raise_for_status()
        content = await r.aread()
        import io, zipfile
        zip_mem = io.BytesIO(content)
        with zipfile.ZipFile(zip_mem) as zf:
            for file in zf.namelist():
                if file.endswith(('.st', '.lua', '.ks', '.manifest')):
                    file_content = zf.read(file)
                    log.info(f"Extracted: {file}")
                    async with aiofiles.open(depot_cache_path / Path(file).name, 'wb') as f:
                        await f.write(file_content)
        return True
    except Exception:
        return False


async def gdata_download(app_id: str) -> bool:
    url = f"https://steambox.gdata.fun/cnhz/qingdan/{app_id}.zip"
    depot_cache_path = Path(os.getcwd())
    try:
        r = await client.get(url, timeout=60)
        r.raise_for_status()
        content = await r.aread()
        import io, zipfile
        zip_mem = io.BytesIO(content)
        with zipfile.ZipFile(zip_mem) as zf:
            for file in zf.namelist():
                if file.endswith(('.st', '.lua', '.ks', '.manifest')):
                    file_content = zf.read(file)
                    async with aiofiles.open(depot_cache_path / Path(file).name, 'wb') as f:
                        await f.write(file_content)
        return True
    except Exception:
        return False


async def cysaw_download(app_id: str) -> bool:
    url = f"https://cysaw.top/uploads/{app_id}.zip"
    depot_cache_path = Path(os.getcwd())
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    try:
        r = await client.get(url, headers=headers, timeout=60)
        r.raise_for_status()
        content = await r.aread()
        import io, zipfile
        zip_mem = io.BytesIO(content)
        with zipfile.ZipFile(zip_mem) as zf:
            for file in zf.namelist():
                if file.endswith(('.st', '.lua', '.ks', '.manifest')):
                    file_content = zf.read(file)
                    async with aiofiles.open(depot_cache_path / Path(file).name, 'wb') as f:
                        await f.write(file_content)
        return True
    except Exception:
        return False


async def shikilua_qwq_download(app_id: str) -> bool:
    bucket = get_qwq_bucket_name(app_id)
    filename = get_qwq_encrypted_file_name(app_id, bucket)
    relative_path = f"{QWQ_ROOT_DIR}/{bucket}/{filename}"
    repo = f"{QWQ_REPO_OWNER}/{QWQ_REPO_NAME}"
    depot_cache_path = Path(os.getcwd())

    if os.environ.get('IS_CN') == 'yes':
        url_list = [
            f'https://ghfast.top/https://raw.githubusercontent.com/{repo}/{QWQ_BRANCH}/{relative_path}',
            f'https://jsdelivr.pai233.top/gh/{repo}@{QWQ_BRANCH}/{relative_path}',
            f'https://cdn.jsdmirror.com/gh/{repo}@{QWQ_BRANCH}/{relative_path}',
            f'https://raw.gitmirror.com/{repo}/{QWQ_BRANCH}/{relative_path}',
            f'https://raw.dgithub.xyz/{repo}/{QWQ_BRANCH}/{relative_path}',
            f'https://gh.akass.cn/{repo}/{QWQ_BRANCH}/{relative_path}',
            f'https://raw.githubusercontent.com/{repo}/{QWQ_BRANCH}/{relative_path}'
        ]
    else:
        url_list = [f'https://raw.githubusercontent.com/{repo}/{QWQ_BRANCH}/{relative_path}']

    content = None
    for url in url_list:
        try:
            r = await client.get(url, timeout=30)
            if r.status_code == 200:
                content = r.read()
                break
        except Exception:
            continue

    if not content:
        return False

    try:
        decrypted_lua = decrypt_qwq_payload(content, bucket, filename)
        log.info(f"Decryption successful: {app_id}.lua")
        async with aiofiles.open(depot_cache_path / f"{app_id}.lua", 'w', encoding="utf-8") as f:
            await f.write(decrypted_lua)
        return True
    except Exception:
        return False


async def main(app_id: str, repos: list) -> bool:
    app_id_list = list(filter(str.isdecimal, app_id.strip().split('-')))
    if not app_id_list:
        log.error('Invalid App ID')
        return False
    app_id = app_id_list[0]

    # Get game name early
    game_name = await get_game_name(app_id)

    github_token = config.get("Github_Personal_Token", "")
    headers = {'Authorization': f'Bearer {github_token}'} if github_token else None

    for selected_repo in repos:
        try:
            log.info(f'Trying repository: {selected_repo}')

            if selected_repo.startswith('Steam tools'):
                manifests = await get_data_local(app_id)
                await depotdownloadermod_add(app_id, manifests, game_name)
                log.info(f'Import successful: {app_id} → {game_name}')
                await client.aclose()
                return True

            elif selected_repo == 'PrintedWaste':
                if await printedwaste_download(app_id):
                    manifests = await get_data_local(app_id)
                    await depotdownloadermod_add(app_id, manifests, game_name)
                    log.info(f'Import successful: {app_id} → {game_name}')
                    await client.aclose()
                    return True

            elif selected_repo == 'steambox.gdata.fun':
                if await gdata_download(app_id):
                    manifests = await get_data_local(app_id)
                    await depotdownloadermod_add(app_id, manifests, game_name)
                    log.info(f'Import successful: {app_id} → {game_name}')
                    await client.aclose()
                    return True

            elif selected_repo == 'cysaw.top':
                if await cysaw_download(app_id):
                    manifests = await get_data_local(app_id)
                    await depotdownloadermod_add(app_id, manifests, game_name)
                    log.info(f'Import successful: {app_id} → {game_name}')
                    await client.aclose()
                    return True

            elif selected_repo == 'ShikieikiC/ShikiLuaQwQ':
                await checkcn()
                if await shikilua_qwq_download(app_id):
                    manifests = await get_data_local(app_id)
                    await depotdownloadermod_add(app_id, manifests, game_name)
                    log.info(f'Import successful: {app_id} → {game_name}')
                    await client.aclose()
                    return True

            elif selected_repo == 'luckygametools/steam-cfg':
                await checkcn()
                await check_github_api_rate_limit(headers)
                url = f'https://api.github.com/repos/{selected_repo}/contents/steamdb2/{app_id}'
                r_json = await fetch_info(url, headers)
                if r_json and isinstance(r_json, list):
                    path = [item['path'] for item in r_json if item['name'] == '00000encrypt.dat'][0]
                    manifests = await get_data(app_id, path, selected_repo)
                    await depotdownloadermod_add(app_id, manifests, game_name)
                    log.info(f'Import successful: {app_id} → {game_name}')
                    await client.aclose()
                    return True

            else:
                await checkcn()
                await check_github_api_rate_limit(headers)
                url = f'https://api.github.com/repos/{selected_repo}/branches/{app_id}'
                r_json = await fetch_info(url, headers)
                if r_json and 'commit' in r_json:
                    sha = r_json['commit']['sha']
                    url = r_json['commit']['commit']['tree']['url']
                    r2_json = await fetch_info(url, headers)
                    if r2_json and 'tree' in r2_json:
                        manifests = [item['path'] for item in r2_json['tree'] if item['path'].endswith('.manifest')]
                        for item in r2_json['tree']:
                            await get_manifest(app_id, sha, item['path'], selected_repo)
                        await depotdownloadermod_add(app_id, manifests, game_name)
                        log.info(f'Import successful: {app_id} → {game_name}')
                        await client.aclose()
                        return True

        except Exception as e:
            # Non-critical: just log and continue to next repo
            log.warning(f'Repository {selected_repo} failed (continuing): {type(e).__name__}')

    log.error(f'All repositories failed for AppID: {app_id}')
    await client.aclose()
    return False


if __name__ == '__main__':
    init()
    try:
        repos = [
            'ikun0014/ManifestHub',
            'Auiowu/ManifestAutoUpdate',
            'tymolu233/ManifestAutoUpdate',
            'SteamAutoCracks/ManifestHub',
            'oureveryday/ShikiLuaQwQ_old',
            'PrintedWaste',
            'steambox.gdata.fun',
            'cysaw.top',
            'sean-who/ManifestAutoUpdate',
            'luckygametools/steam-cfg',
            'Steam tools .lua/.st/.ks/.qwq script (Local file)'
        ]

        app_id = input(f"{Fore.CYAN}{Back.BLACK}{Style.BRIGHT}Please enter the game AppID: {Style.RESET_ALL}").strip()

        # Always use all repositories
        log.info("Using all repositories automatically...")
        asyncio.run(main(app_id, repos))

        print(f"\n{Fore.GREEN}Done. Press any key to exit...{Style.RESET_ALL}")
        os.system('pause')

    except KeyboardInterrupt:
        log.info("Program has exited")
    except SystemExit:
        sys.exit()
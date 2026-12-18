from pathlib import Path

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"

DATA_DIR = Path("data") / "plugin_data" / "astrbot_plugin_sts2_stats"
STS2_CACHE_FILE = DATA_DIR / "sts2_cache.json"
STS2_IMAGE_CACHE_DIR = DATA_DIR / "sts2_icon_cache"
STS2_IMAGES_DIR = DATA_DIR / "sts2_images"

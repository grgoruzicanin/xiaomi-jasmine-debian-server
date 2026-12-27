"""Hardware identity and installation limits for this repository's one target."""

MODEL = "Xiaomi Mi A2"
PRODUCT = "jasmine"
COMPATIBLE = f"xiaomi,{PRODUCT}"
SOC = "sdm660"
SOC_ID = 317
DTB = f"qcom/{SOC}-xiaomi-{PRODUCT}.dtb"
FIRMWARE_DIR = f"qcom/{SOC}/{PRODUCT}"

GPT_BLOCK_SIZE = 512
BOOT_SIZE = 64 << 20
REQUIRES = {
    "product": [PRODUCT], "soc_id": SOC_ID,
    "partitions": {"boot_a": BOOT_SIZE, "boot_b": BOOT_SIZE,
                   "vbmeta_a": 64 << 10, "vbmeta_b": 64 << 10},
    "min_userdata": 16 << 30,
}

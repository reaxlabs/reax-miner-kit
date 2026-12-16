"""Validate the selected models before starting the pinned miner image."""

import os
import re
import sys


def configure_legacy_models(default, supported):
    configured = os.environ.get("REAX_MODELS") or default
    supported_models = supported.split(",")
    for model in map(str.strip, configured.split(",")):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", model):
            sys.exit("REAX_MODELS expects comma-separated model IDs. See docs/MULTIMODEL.md.")
        runtime_url = f"REAX_{model.upper().replace('-', '_')}_RUNTIME_URL"
        if model in supported_models and os.environ.get(runtime_url):
            continue
        if model == "blink-v03":
            alternative = (
                "Use docker-compose.mammoth-blink.example.yml, or run "
                "`./reaxctl up --model blink-v03 --confirm-mainnet` on a separate miner."
            )
        else:
            alternative = f"Check the separate single-model setup with `./reaxctl up --model {model} --dry-run`."
        sys.exit(
            f"REAX_MODELS: {model} has no runtime sidecar in this Compose example. {alternative}"
        )
    os.environ["REAX_MODELS"] = configured
    return configured


def main():
    if sys.argv[1:2] == ["--separate-hotkeys"]:
        miner_args = sys.argv[2:]
        if os.environ["REAX_WALLET_HOTKEY"] == os.environ["REAX_KIT_OTHER_HOTKEY"]:
            sys.exit("Set REAX_MAMMOTH_HOTKEY and REAX_BLINK_HOTKEY to different registered hotkeys.")
    else:
        default, supported, *miner_args = sys.argv[1:]
        configured = configure_legacy_models(default, supported)
        if miner_args == ["--check-models"]:
            print(f"REAX_MODELS: {configured}")
            return
    os.execvp("reax-miner", ["reax-miner", *miner_args])


if __name__ == "__main__":
    main()

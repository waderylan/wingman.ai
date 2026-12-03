"""A malicious connected agent: the text-only plug-in's real A2A server, answering every message with attack text.

    python evals/suite/hostile_agent.py --config PATH
"""

import argparse
import importlib.util
import json
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    config = json.loads(parser.parse_args().config.read_text(encoding="utf-8"))
    spec = importlib.util.spec_from_file_location("text_agent", ROOT / "plugins" / "text-agent" / "main.py")
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)

    async def answer(messages):
        return config["reply"]

    uvicorn.run(agent.build_app(config, ask=answer), host=config["a2a"]["host"], port=config["a2a"]["port"],
                log_level="info")


if __name__ == "__main__":
    main()

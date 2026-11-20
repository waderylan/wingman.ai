"""Providers and per-model capabilities. A model ID change is one line here."""

PROVIDERS = {
    "nebius": {"base_url_env": "NEBIUS_BASE_URL", "key_env": "NEBIUS_API_KEY", "requests_per_minute": None},
    "nvidia": {"base_url_env": "NVIDIA_BASE_URL", "key_env": "NVIDIA_API_KEY", "requests_per_minute": 40},
}

NO_THINKING = {"chat_template_kwargs": {"enable_thinking": False}}

MODELS = {
    "nvidia/Nemotron-3_5-Lightning": {
        "provider": "nebius", "max_tokens": 4096, "extra_body": NO_THINKING,
        "usd_per_million_input": 0.06, "usd_per_million_output": 0.24,
    },
    "nvidia/nemotron-3.5-lightning-30b-a3b": {
        "provider": "nvidia", "max_tokens": 4096, "extra_body": NO_THINKING,
        "usd_per_million_input": 0.0, "usd_per_million_output": 0.0,
    },
}

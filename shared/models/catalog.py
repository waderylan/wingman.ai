"""Providers and per-model capabilities. A model ID change is one line here."""

# force_single_tool: name the tool in tool_choice when only one is offered; otherwise send "auto".
PROVIDERS = {
    "nebius": {"base_url_env": "NEBIUS_BASE_URL", "key_env": "NEBIUS_API_KEY", "requests_per_minute": None,
               "hosts": ["api.tokenfactory.nebius.com"],
               "force_single_tool": False},
    "nvidia": {"base_url_env": "NVIDIA_BASE_URL", "key_env": "NVIDIA_API_KEY", "requests_per_minute": 40,
               "hosts": ["integrate.api.nvidia.com"],
               "force_single_tool": True},
}

NO_THINKING = {"chat_template_kwargs": {"enable_thinking": False}}
REASONING = {"chat_template_kwargs": {"enable_thinking": True}}

MODELS = {
    "MiniMaxAI/MiniMax-M3.1-Flash": {
        "provider": "nebius", "max_tokens": 8192,
        "usd_per_million_input": 0.15, "usd_per_million_output": 0.60,
    },
    "minimaxai/minimax-m3.1-flash": {
        "provider": "nvidia", "max_tokens": 8192,
        "usd_per_million_input": 0.0, "usd_per_million_output": 0.0,
    },
    "zai-org/GLM-5.3-Flash": {
        "provider": "nebius", "max_tokens": 4096, "extra_body": NO_THINKING,
        "usd_per_million_input": 0.15, "usd_per_million_output": 0.50,
    },
    "nvidia/Nemotron-3.5-Super-VL": {
        "provider": "nebius", "max_tokens": 8192, "extra_body": REASONING,
        "usd_per_million_input": 0.30, "usd_per_million_output": 0.90,
    },
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {
        "provider": "nvidia", "max_tokens": 8192, "extra_body": REASONING,
        "usd_per_million_input": 0.0, "usd_per_million_output": 0.0,
    },
    "nvidia/Nemotron-3_5-Lightning": {
        "provider": "nebius", "max_tokens": 4096, "extra_body": NO_THINKING,
        "usd_per_million_input": 0.06, "usd_per_million_output": 0.24,
    },
    "nvidia/nemotron-3.5-lightning-30b-a3b": {
        "provider": "nvidia", "max_tokens": 4096, "extra_body": NO_THINKING,
        "usd_per_million_input": 0.0, "usd_per_million_output": 0.0,
    },
    "Qwen/Qwen3-235B-A22B-Instruct-2507": {
        "provider": "nebius", "max_tokens": 2048,
        "usd_per_million_input": 0.20, "usd_per_million_output": 0.60,
    },
}


# Strategy and consistency calls return a constrained JSON object that code validates, so they run without extended
# reasoning. Binding picks exact times and values, so it keeps reasoning.
PLANNING_WITHOUT_THINKING = {"synthesis": NO_THINKING, "public_consistency": NO_THINKING}

COORDINATOR_MODELS = {
    "nvidia/Nemotron-3.5-Super-VL": {**MODELS["nvidia/Nemotron-3.5-Super-VL"], "structured": False,
                                     "purpose_extra_body": PLANNING_WITHOUT_THINKING},
    "Qwen/Qwen3-235B-A22B-Instruct-2507": {**MODELS["Qwen/Qwen3-235B-A22B-Instruct-2507"], "structured": True},
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {
        **MODELS["nvidia/nemotron-3.5-super-vl-120b-a12b"], "structured": True,
        "purpose_extra_body": PLANNING_WITHOUT_THINKING,
        "unsupported_schema_keywords": ("uniqueItems",),
    },
}

"""Story Provider 路由，根据名称创建对应 Provider。"""

from __future__ import annotations

from .base import StoryProvider


def create_story_provider(name: str, **kwargs) -> StoryProvider:
    """根据名称创建 Story Provider。

    Args:
        name: Provider 名称，目前支持 "mock"、"openai"、"gemini"、"zhipu"、"ollama" 和 "grok"。
        **kwargs: 传递给 Provider 构造函数的参数。

    Returns:
        StoryProvider 实例。

    Raises:
        ValueError: 不支持的 Provider 名称。
    """
    if name == "mock":
        from .mock_provider import MockStoryProvider

        return MockStoryProvider(**kwargs)
    if name == "openai":
        from .openai_provider import OpenAIChatProvider

        return OpenAIChatProvider(**kwargs)
    if name == "gemini":
        from .gemini_provider import GeminiStoryProvider

        return GeminiStoryProvider(**kwargs)

    if name == "zhipu":
        from .zhipu_provider import ZhipuChatProvider

        return ZhipuChatProvider(**kwargs)

    if name == "ollama":
        from .ollama_provider import OllamaChatProvider

        return OllamaChatProvider(**kwargs)

    if name == "grok":
        from .grok_provider import GrokChatProvider

        return GrokChatProvider(**kwargs)

    raise ValueError(f"Unsupported story provider: {name}")

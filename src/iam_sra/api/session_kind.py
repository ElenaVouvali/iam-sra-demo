"""Small mode discriminator shared by the API adapter and session service."""


def chat_session(engine):
    """Return the model-led chat engine or None for a legacy assessment engine."""
    return engine if getattr(engine, 'is_fn_chat_session', False) else None

"""Validation shared by typed and transcribed conversation input."""


def conversation_text(value: str) -> str:
    if '\x00' in value:
        raise ValueError('Conversation text cannot contain a null character.')
    return value

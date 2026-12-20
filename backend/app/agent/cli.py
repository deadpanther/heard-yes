"""Text chat in the terminal: uv run python -m app.agent.cli"""

import logging

from app.agent.runtime import ChatSession
from app.main import check_startup


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="  · %(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    check_startup()
    session = ChatSession()
    try:
        print(f"Assistant: {session.greet()}\n(type 'quit' to exit)")
        while True:
            try:
                text = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if text.lower() in {"quit", "exit"}:
                break
            if text:
                print(f"Assistant: {session.send(text)}  [{session.session.conversation.active_agent}]")
    finally:
        session.ehr.close()


if __name__ == "__main__":
    main()

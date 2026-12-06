"""Collect posts by just pressing Ctrl+C.

Run this in a second terminal while you scroll LinkedIn / WhatsApp:
    python clip_collector.py
Select a post's text, press Ctrl+C, and it is queued (PM posts only, duplicates ignored).
Then click "Analyze queue" in the app. Stop with Ctrl+C in this terminal.
"""
import sys
import time

import pyperclip

import store
from agent import PM_WORDS

MIN_CHARS = 80
sys.stdout.reconfigure(errors="replace")


def main():
    print("Watching clipboard... copy job posts now (Ctrl+C here to stop).")
    last = pyperclip.paste() or ""          # ignore whatever was copied before starting
    added = 0
    while True:
        try:
            time.sleep(0.7)
            text = (pyperclip.paste() or "").strip()
        except KeyboardInterrupt:
            break
        except pyperclip.PyperclipException:
            continue
        if not text or text == last:
            continue
        last = text
        if len(text) < MIN_CHARS or not PM_WORDS.search(text):
            print(f"  · ignored (not a PM post): {text[:50]!r}")
        elif store.add_item(text, source="clipboard"):
            added += 1
            print(f"  ✓ queued #{added}: {text[:70]!r}")
            try:
                import winsound
                winsound.MessageBeep()
            except Exception:
                pass
        else:
            print("  · already collected earlier")
    print(f"\nStopped. {added} new posts queued. Open the app and click 'Analyze queue'.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")

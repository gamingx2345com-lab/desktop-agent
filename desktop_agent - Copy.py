import asyncio
import base64
import io
import json
import os
import subprocess
import time
import edge_tts
from google import genai
from google.genai import types
import openpyxl
import pyautogui
import pygame
import speech_recognition as sr


# --- CONFIGURATION ---
GEMINI_API_KEY = "AQ.Ab8RN6KkujWqYnSWSGsqPYGoW3_9kAPQfZEZ2L84DpidQV8LQw"  # Get your free key at https://google.com
MODEL = "gemini-3.5-flash-lite"  # Primary free-tier multimodal model
FALLBACK_MODELS = [MODEL, "gemini-3-flash-preview", "gemini-2.5-flash-lite"]
BRITISH_VOICE = "en-GB-RyanNeural"  # Alternatives: en-GB-SoniaNeural, en-GB-LibbyNeural
MAX_STEPS = 8
SHUTDOWN_PHRASES = {"exit", "quit", "shut down", "shutdown", "switch off", "turn off", "goodbye", "stop agent"}

client = genai.Client(api_key=GEMINI_API_KEY)

# Enable PyAutoGUI fail-safe (slam mouse into top-left corner to abort anytime)
pyautogui.FAILSAFE = True


# --- VOICE: BRITISH TEXT-TO-SPEECH ---
async def _generate_speech(text, filename="reply.mp3"):
    communicate = edge_tts.Communicate(text, BRITISH_VOICE)
    await communicate.save(filename)


def speak(text):
    print(f"\n[Agent]: {text}")
    try:
        asyncio.run(_generate_speech(text))
        pygame.mixer.init()
        pygame.mixer.music.load("reply.mp3")
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            time.sleep(0.1)
        pygame.mixer.quit()
        os.remove("reply.mp3")
    except Exception as e:
        print(f"[TTS Error]: {e}")


# --- VOICE: MICROPHONE LISTENER ---
def listen():
    recognizer = sr.Recognizer()
    with sr.Microphone() as source:
        print("\n[Listening... Speak now]")
        recognizer.adjust_for_ambient_noise(source, duration=0.5)
        try:
            audio = recognizer.listen(source, timeout=8, phrase_time_limit=15)
            command = recognizer.recognize_google(audio)
            print(f"[You]: {command}")
            return command
        except sr.WaitTimeoutError:
            return ""
        except sr.UnknownValueError:
            speak("Sorry, I didn't quite catch that.")
            return ""
        except Exception as e:
            print(f"[Mic Error]: {e}")
            return ""


# --- SCREENSHOT HELPER ---
def capture_screen():
    screenshot = pyautogui.screenshot()
    buffer = io.BytesIO()
    screenshot.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


# --- SYSTEM & SOFTWARE TOOLS ---
def execute_action(cmd):
    action = cmd.get("action")

    try:
        # 1. Open any application
        if action == "open_app":
            app_name = cmd.get("app", "")
            subprocess.Popen(f"start {app_name}", shell=True)
            time.sleep(2)
            return f"Launched {app_name}."

        # 2. Run CMD or PowerShell commands
        elif action == "run_shell":
            shell_type = cmd.get("shell", "cmd").lower()
            command = cmd.get("command", "")
            if shell_type == "powershell":
                res = subprocess.run(["powershell", "-Command", command], capture_output=True, text=True)
            else:
                res = subprocess.run(command, shell=True, capture_output=True, text=True)
            output = res.stdout.strip() or res.stderr.strip() or "Command executed."
            return output[:500]

        # 3. Create standard code/text files (Python, Lua for Nezur, TXT, etc.)
        elif action == "create_file":
            filepath = cmd.get("path", "output.txt")
            content = cmd.get("content", "")
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(content)
            return f"File saved to {filepath}."

        # 4. Create MS Word Document (.docx)
        elif action == "create_word":
            filepath = cmd.get("path", "document.docx")
            title = cmd.get("title", "")
            body = cmd.get("content", "")
            doc = docx.Document()
            if title:
                doc.add_heading(title, 0)
            doc.add_paragraph(body)
            doc.save(filepath)
            os.startfile(filepath)  # Opens it in MS Word
            return f"Created and opened Word document: {filepath}"

        # 5. Create MS Excel Spreadsheet (.xlsx)
        elif action == "create_excel":
            filepath = cmd.get("path", "spreadsheet.xlsx")
            rows = cmd.get("rows", [["Header 1", "Header 2"], ["Data 1", "Data 2"]])
            wb = openpyxl.Workbook()
            ws = wb.active
            for row in rows:
                ws.append(row)
            wb.save(filepath)
            os.startfile(filepath)  # Opens it in MS Excel
            return f"Created and opened Excel sheet: {filepath}"

        # 6. Type directly into active window (VS Code, Nezur editor, Notepad, etc.)
        elif action == "type_text":
            text = cmd.get("text", "")
            pyautogui.write(text, interval=0.02)
            if cmd.get("press_enter", False):
                pyautogui.press("enter")
            return "Typed text into active window."

        # 7. Keyboard shortcuts (e.g., ["ctrl", "s"] or ["win", "r"])
        elif action == "hotkey":
            keys = cmd.get("keys", [])
            pyautogui.hotkey(*keys)
            return f"Pressed hotkey: {'+'.join(keys)}"

        # 8. Click screen coordinates
        elif action == "click":
            x, y = int(cmd.get("x", 0)), int(cmd.get("y", 0))
            pyautogui.click(x, y)
            return f"Clicked at ({x}, {y})."

        elif action == "done":
            return "DONE"

        return "Unknown action."
    except Exception as e:
        return f"Action failed: {str(e)}"


# --- MAIN AGENT LOOP ---
def process_request(user_goal):
    width, height = pyautogui.size()
    history = []

    system_prompt = f"""
    You are an autonomous Windows desktop assistant. Screen resolution: {width}x{height}.
    You can control the PC using JSON actions. Respond ONLY with a single valid JSON object.

    Available actions:
    1. {{"action": "open_app", "app": "code"}} (Use "code" for VS Code, "winword" for Word, "excel" for Excel, "cmd", "powershell", or full .exe path for apps like Nezur)
    2. {{"action": "run_shell", "shell": "cmd" or "powershell", "command": "your command"}}
    3. {{"action": "create_file", "path": "script.lua", "content": "print('hello')"}}
    4. {{"action": "create_word", "path": "report.docx", "title": "Title", "content": "Paragraph text"}}
    5. {{"action": "create_excel", "path": "data.xlsx", "rows": [["Name", "Age"], ["Alice", 30]]}}
    6. {{"action": "type_text", "text": "code or text to type", "press_enter": true}}
    7. {{"action": "hotkey", "keys": ["ctrl", "s"]}}
    8. {{"action": "click", "x": 500, "y": 300}}
    9. {{"action": "done", "reply": "Spoken response in British English confirming completion"}}

    Rules:
    - Prefer `create_word`, `create_excel`, `create_file`, or `run_shell` over manual clicking whenever possible.
    - If typing code into an open editor (like VS Code or Nezur), click the editor area first, then use `type_text`.
    - When the user's goal is complete, return the "done" action with a polite, concise British reply.
    """

    for step in range(MAX_STEPS):
        screenshot = pyautogui.screenshot()
        prompt = f"User Goal: {user_goal}\nHistory of actions taken so far: {json.dumps(history)}\nWhat is the next single JSON action?"

        response = None
        for candidate_model in FALLBACK_MODELS:
            try:
                response = client.models.generate_content(
                    model=candidate_model,
                    contents=[screenshot, prompt],
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        response_mime_type="application/json",
                    ),
                )
                break
            except Exception as e:
                if "503" in str(e) or "UNAVAILABLE" in str(e):
                    print(f"[{candidate_model} busy (503), trying next model...]")
                    time.sleep(2)
                else:
                    raise e

        if response is None:
            speak("Google's servers are busy right now. I'm still here—try your command again in a moment.")
            return

        raw_output = response.text
        try:
            command = json.loads(raw_output)
        except json.JSONDecodeError:
            print(f"[JSON Parse Error]: {raw_output}")
            break

        print(f"[Step {step + 1}]: {command}")

        if command.get("action") == "done":
            speak(command.get("reply", "All sorted for you."))
            return

        result = execute_action(command)
        history.append({"step": step + 1, "command": command, "result": result})
        time.sleep(1)

    speak("I've finished the steps, though you may want to double-check the screen.")


# --- ENTRY POINT ---
if __name__ == "__main__":
    speak("Hello! Desktop agent ready. I will stay active until you tell me to shut down.")
    while True:
        try:
            mode = input("\nPress [ENTER] to speak, type a command, or type 'shut down' to quit: ").strip()

            if mode == "":
                user_input = listen()
            else:
                user_input = mode

            if not user_input:
                continue

            # Check if you asked to shut down (by voice or text)
            if user_input.lower().strip(".!?") in SHUTDOWN_PHRASES:
                speak("Shutting down now. Goodbye!")
                break

            process_request(user_input)
            print("\n[Ready for your next command...]")

        except KeyboardInterrupt:
            print("\n[Interrupted by user]")
            break
        except Exception as e:
            print(f"\n[Error occurred, keeping agent running]: {e}")

@echo off
rem Push-to-talk voice control for MagicQ. Hold F9, speak, release.
rem Add  --llm haiku  for free-form speech (needs ANTHROPIC_API_KEY or `ant auth login`), --dry-run to only print.
cd /d "%~dp0"
".venv\Scripts\python.exe" voice.py --mode ptt --key f9 --speak %*
pause

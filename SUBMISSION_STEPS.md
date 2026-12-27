# Fast submission steps (Windows)

## 1. Open and run

1. Extract `Twiggy-Genie-Official-Dataset-Project.zip`.
2. Open the extracted `twiggy-genie` folder in VS Code.
3. Double-click `RUN_WINDOWS.bat` (or use the PowerShell commands in `README.md`).
4. Open http://127.0.0.1:8000 and create a user profile.

## 2. Demonstrate the main flow

Use a profile with city `Bengaluru`, diet `veg`, allergen `peanut`, budget `500`. In Genie send:

`Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian.`

Show the visible tools and live cart. Click **Preview order**, inspect the total, and only then click **Confirm & place**.

## 3. Run verification

Double-click `CHECK_SUBMISSION.bat`, or run:

```powershell
python -m pytest -q
python -m compileall -q app import_dataset.py evaluate_intents.py
python evaluate_intents.py --limit 40
```

Expected local results: **8 pytest tests pass** and **40/40 supplied intents pass**.

## 4. Verify MCP

- Run `npx @modelcontextprotocol/inspector` in a separate terminal (Node.js/npm required).
- Choose Streamable HTTP.
- URL: `http://127.0.0.1:8000/mcp`
- Header: `Authorization: Bearer YOUR_TOKEN`
- Get a test token from `POST /api/eval/token`; PowerShell instructions are in `README.md`.
- Check that all eight tools are listed. Keep the bearer token private.

The official MCP SDK is declared in `requirements.txt`; this preparation environment was offline and could not install it. On an internet-connected machine, `RUN_WINDOWS.bat` installs it. The included lightweight JSON-RPC fallback is for local/offline verification, not a replacement for the official SDK in deployment.

## 5. Push to GitHub

Create a **public** GitHub repository named `twiggy-genie` after the brief unlocks. From the project folder:

```bash
git init
git add .
git status
git commit -m "Build Twiggy Genie AI food ordering agent"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/twiggy-genie.git
git push -u origin main
```

Replace `YOUR_USERNAME`. Check `git status` before committing. Never upload `.env`, a token, `.venv` or `twiggy.db`.

# JISAN SQUAD BR RANK GLORY BOT

**Brand:** JISAN SQUAD  
**Mode:** Battle Royale Rank Glory  
**Version:** Full Mixed (Web + Core Engine)

## Features
- Full Web Dashboard (port **20000**)
- Auto Guest Account Generator
- Squad / Team system (3 bots per team)
- Clan auto-join
- Glory counter
- Anti-ban jitter & movement
- Collision recovery movement profiles included
- Token cache + Device fingerprint

## How to Run

```bash
pip install -r requirements.txt
python app.py
```

Or with autoload existing accounts:
```bash
python app.py --autoload
```

## Default Login
- Username: `admin`
- Password: `JISAN`

## Files
- `app.py`          → Main Web System + Launcher
- `br_engine.py`    → Core BR Rank Glory Engine
- `guest_generator.py` → Account creator
- `collision_recovery_movement_profiles.json` → Realistic movement data
- `templates/`      → Web UI
- `accounts.json`   → Your accounts

## Notes
- Only Battle Royale mode
- Use test accounts first
- Admin panel password can be changed with env: `ADMIN_PASSWORD=yourpass`

## Web Dashboard (Fixed)

After running `python app.py` the web server starts automatically:

- Login     : http://127.0.0.1:20000/login
- Dashboard : http://127.0.0.1:20000/dashboard
- Admin     : http://127.0.0.1:20000/admin-panel

**Credentials**
- Username: `admin`
- Password: `JISAN`

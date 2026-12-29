# Talaria

## Start on Windows 11
1. Install Python 3 from python.org, including the `py` launcher.
2. Extract the folder, then double-click `start.bat`.
3. On the first run, set `password` (and `username`) in `config.json`, save, and run `start.bat` again.
4. Allow Python through Windows Firewall on private networks if prompted.
5. Open http://localhost:8000 and sign in. Keep the console window open.

## Android
HTTPS is required for PWA installation and the native share sheet. A plain `http://192.168.x.x` address provides neither.

One option is Tailscale Funnel on the PC only: run `tailscale funnel --bg 8000` and open the HTTPS address it prints. The sign-in page is then public and has no login lockout, so use a long, unique password.
Check it with `tailscale funnel status`, or turn it off with `tailscale funnel --https=443 off`.

* PWA: open the address in Chrome or Firefox, then use the browser menu to install or add to the home screen.
* FeedMe: choose the FreshRSS or Google Reader compatible account type. Server: the same address
  (if a FreshRSS style URL is requested, append `/api/greader.php`). Use the username and password from `config.json`.

## Separate frontend (GitHub Pages)
1. Publish the contents of `frontend/`.
2. Set `API_BASE_URL` in `config.js` to the HTTPS backend address (no trailing slash).
3. Add the Pages origin to `cors_origins`, e.g. `["https://name.github.io"]`, and restart.

## Notes
* The web list shows up to 200 items per view. Reopen the view to load more.
* Starring is not stored, including stars set in FeedMe.
* Folders exist only while they contain a feed.
* Changing the password signs out all clients. Back up `backend/reader.db` and `config.json` with the server stopped.
# Framekeep

Saves videos from over a thousand sites as MP4, with the subtitles burned in if you want them, or just the sound as MP3. For Windows 11, and for Macs with an Apple chip.

![Framekeep's start screen](docs/framekeep.png)

## Installing it on Windows

Download `FramekeepSetup.exe` from the [latest release](https://github.com/Dark4pooria/Framekeep/releases/latest), open it and press **Install**. It adds Framekeep to the Start menu.
The usual folder needs no administrator. If you choose a protected one, such as Program Files, Windows asks for permission, and asks again for updates.
To update, open a newer `FramekeepSetup.exe`: your settings, sign-ins and videos stay.
To remove it, go to **Windows Settings > Apps > Installed apps**.

The installer isn't signed with a paid certificate, so Windows may warn about a copy that was downloaded from the internet.

## Installing it on a Mac

You need a Mac with an Apple chip (M1 or newer) and macOS 13 or later. It doesn't run on Intel Macs.

1. Download `Framekeep.dmg` from the [latest release](https://github.com/Dark4pooria/Framekeep/releases/latest), open it and drag Framekeep into Applications.
2. Open Framekeep. The first time, your Mac blocks it, because it isn't signed with Apple's paid certificate. Choose **Done**, not **Move to Trash**.
3. Open **System Settings > Privacy & Security**, scroll down and press **Open Anyway**. It's there for about an hour after your Mac blocked the app.

To update, do the same with a newer `Framekeep.dmg`: your settings, sign-ins and videos stay. If your Mac then asks about the Keychain, that's Framekeep reading your saved sign-in: choose **Always Allow**.
To remove it, sign out of both accounts in Framekeep's settings, then drag Framekeep from Applications to the Trash.

## Using it

1. Copy a video's link and press **Paste**. A link to a playlist, a channel or a page with several videos shows a list to pick from.
2. Choose the quality and the subtitle language, or **Sound only**.
3. Press **Download**. Downloads run along the bottom. You can add more while they work.

YouTube usually needs you to sign in, and BiliBili (bilibili.tv) needs it for 720p. Both are in **Settings**.

If a site stops working, try **Settings > Downloader > Update**. Sites change often, and the downloader follows.

Only save videos you have the right to save.

## What doesn't work

- **Copy-protected services**, such as Spotify, Deezer, Netflix and most films on Tubi.
- **Vimeo, Reddit and some Instagram posts**, which only share videos with signed-in people.
- **Likee, Audiomack, Naver and Vevo**, whose support in the downloader is broken at the moment (December 2026).
- **Colour emoji in burned-in subtitles**, on a Mac. They are left out.

## Safety

- You sign in on the site's own page, in a separate private window. Framekeep never sees your password.
- Only the YouTube or BiliBili session is kept, encrypted for your Windows account or in your Mac's Keychain, and it is only ever sent to that site.
- Links to this computer or your home network are refused, and so are instructions hidden inside links.
- Every download is checked to be a real video or sound file before it is opened, and can't make the program read your other files.
- Nothing is sent anywhere except to the sites you download from, and to GitHub when you press Update.

## Building it yourself

You need Windows 11 and Python 3.12. In PowerShell, in this folder:

    py -3.12 -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt
    powershell -ExecutionPolicy Bypass -File get-tools.ps1        downloads yt-dlp, FFmpeg and Deno into bin
    powershell -ExecutionPolicy Bypass -File build.ps1            makes the Framekeep folder
    powershell -ExecutionPolicy Bypass -File installer\build.ps1  makes FramekeepSetup.exe

On a Mac with an Apple chip, with Python 3.12, in Terminal:

    python3.12 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
    mac/get-tools.sh        downloads yt-dlp, FFmpeg and Deno into bin
    mac/build.sh            makes Framekeep.dmg

While working on it (on a Mac, `.venv/bin/python`):

    .venv\Scripts\python -m unittest discover tests               runs the tests
    .venv\Scripts\python app.py                                   opens the app
    .venv\Scripts\python dev_server.py                            shows the interface in a browser, at http://127.0.0.1:8765

`engine/` does the work, `ui/` is the interface, `app.py` is the window, `installer/` is the Windows installer and uninstaller, and `mac/` makes the Mac version. What differs between the two systems is in `engine/windows.py` and `engine/mac.py`.
For a new version, change `VERSION` in `engine/__init__.py` and push a tag with the same number, such as `v1.1.0`: GitHub then tests, builds and publishes both versions.

## What it's built on

[yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org), [Deno](https://deno.com), [Python](https://www.python.org), [pywebview](https://pywebview.flowrl.com), [PyObjC](https://pyobjc.readthedocs.io) and [PyInstaller](https://pyinstaller.org). Their licences are listed in [installer/licences.txt](installer/licences.txt).

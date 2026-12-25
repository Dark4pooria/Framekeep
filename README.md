# Framekeep

Saves videos from over a thousand sites as MP4, with the subtitles burned in if you want them, or just the sound as MP3. Then cut, join and boost them in its simple editor. For Windows 11, and for Macs with an Apple chip.

![Framekeep's list of downloads](docs/framekeep.png)

## Installing it on Windows

Download `FramekeepSetup.exe` from the [latest release](https://github.com/Dark4pooria/Framekeep/releases/latest), open it and press **Install**. It adds Framekeep to the Start menu.
The usual folder needs no administrator. If you choose a protected one, such as Program Files, Windows asks for permission, and asks again for updates.
To update, press **Settings > Look for updates**: Framekeep gets the new version from here, puts it in and opens again. Your settings, sign-ins and videos stay. Versions before 1.2.0 don't have that button, so open a newer `FramekeepSetup.exe` instead.
To remove it, go to **Windows Settings > Apps > Installed apps**.

The installer isn't signed with a paid certificate, so Windows may warn about a copy that was downloaded from the internet.

## Installing it on a Mac

You need a Mac with an Apple chip (M1 or newer) and macOS 13 or later. It doesn't run on Intel Macs.

1. Download `Framekeep.dmg` from the [latest release](https://github.com/Dark4pooria/Framekeep/releases/latest), open it and drag Framekeep into Applications.
2. Open Framekeep. The first time, your Mac blocks it, because it isn't signed with Apple's paid certificate. Choose **Done**, not **Move to Trash**.
3. Open **System Settings > Privacy & Security**, scroll down and press **Open Anyway**. It's there for about an hour after your Mac blocked the app.

To update, press **Settings > Look for updates**: Framekeep gets the new version from here, puts it in and opens again. Your settings, sign-ins and videos stay. Version 1.1.0 doesn't have that button, so do the steps above with a newer `Framekeep.dmg` instead. If your Mac then asks about the Keychain, that's Framekeep reading your saved sign-in: choose **Always Allow**.
To remove it, sign out on Framekeep's **YouTube** and **BiliBili** pages, then drag Framekeep from Applications to the Trash.

## Using it

1. Copy a video's link and paste it anywhere in the window, with the keys or a right-click, or drop it in. A link to a playlist, a channel or a page with several videos shows a list to pick from.
2. Choose the quality and the subtitle language, or **Sound only**.
3. Press **Download**. It joins the list under **Downloads**. You can add more while they work, and edit a finished one with its scissors.

Click a download to see its steps, its speed and where it's saved. The buttons at the top are for the one you picked, and a right-click on any of them shows the same choices.

YouTube usually needs you to sign in, and BiliBili (bilibili.tv) needs it for 720p. Both are on the left, under **Internet**.

If a site stops working, try **Settings > Downloader > Update**. Sites change often, and the downloader follows.

Only save videos you have the right to save.

## Editing

![Framekeep's editor](docs/editor.png)

Press **Editor** on the left and open a video, or drop one into the window. **My videos** has the newest ones you saved. Your videos are never changed: **Save the video** makes a new one.

- **Cut a part out:** press **Select a section**, drag its two edges around the part, then press **Cut it out**. **Keep only this** does the opposite.
- **Trim or split:** drag either end of a clip, or press **Split** to cut it at the white line. **Delete** removes the picked clip, and the rest closes up.
- **Join videos:** press **Add a video** or the **+** at the end. Drag clips to put them in another order. Videos of different sizes and kinds can be mixed.
- **Change the sound:** pick a clip and drag **Volume**, up to 400%. **Auto boost** finds the right loudness for you, and loud moments are held back so they don't crackle. You can also fade the sound in and out.

Every step can be undone. The edit is kept when you close Framekeep.

| Key | What it does |
| --- | --- |
| Space | Play or pause |
| S | Split at the white line |
| I and O | Start and end a section |
| Delete | Delete the section or the clip |
| Left and Right | Move one frame, or with Shift five seconds |
| Up and Down | Go to the previous or next cut |
| F | Fill the window with the picture, and back |
| Ctrl+Z and Ctrl+Y | Undo and redo |

On a Mac, use Cmd instead of Ctrl.

## What doesn't work

- **Copy-protected services**, such as Spotify, Deezer, Netflix and most films on Tubi.
- **Vimeo, Reddit and some Instagram posts**, which only share videos with signed-in people.
- **Likee, Audiomack, Naver and Vevo**, whose support in the downloader is broken at the moment (December 2026).
- **Colour emoji in burned-in subtitles**, on a Mac. They are left out.

## Safety

- You sign in on the site's own page, in a separate private window. Framekeep never sees your password.
- For BiliBili, and for YouTube on a Mac, only that site's session is kept, encrypted for your Windows account or in your Mac's Keychain, and it is only ever sent to that site.
- On Windows, YouTube stays signed in inside a private browser that only Framekeep uses, because Google can tie a sign-in to the browser it was made in. That browser holds your Google sign-in the way any browser does, encrypted for your Windows account. The downloader only gets YouTube's part, for one run at a time. Like any browser's, it's safe from other people who use the PC, but not from a harmful program running under your own account.
- The title of the sign-in window shows which site you're on. Check it before you type a password.
- Signing out makes Framekeep forget the session. If you think someone copied it, also sign that device out in your Google or BiliBili account.
- Links to this computer or your home network are refused, and so are instructions hidden inside links.
- Every download is checked to be a real video or sound file before it is opened, and can't make the program read your other files.
- Editing happens on your computer. The editor can only open the videos you pick, and no website or other computer can ask it for them.
- Framekeep itself sends nothing anywhere except to the sites you download from, and to GitHub when you press **Update** or **Look for updates**. On Windows its windows run on Microsoft Edge's engine, which contacts Microsoft by itself.
- While you're signed in to YouTube on Windows, Framekeep opens YouTube out of sight when it starts and before it looks up a YouTube link, and Google's sign-in page if YouTube has dropped the sign-in. That keeps you signed in.
- A new version is only put in if it's exactly the file that GitHub has in this project's releases.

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
For a new version, change `VERSION` in `engine/__init__.py` and push an annotated tag with the same number, such as `v1.1.0`, whose message says what's new: GitHub then tests, builds and publishes both versions, and **Look for updates** finds them.

## What it's built on

[yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org), [Deno](https://deno.com), [Python](https://www.python.org), [pywebview](https://pywebview.flowrl.com), [PyObjC](https://pyobjc.readthedocs.io), [Inter](https://rsms.me/inter) and [PyInstaller](https://pyinstaller.org). Their licences are listed in [installer/licences.txt](installer/licences.txt).
The film in both pictures is [Big Buck Bunny](https://peach.blender.org), © 2008 Blender Foundation, under [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).

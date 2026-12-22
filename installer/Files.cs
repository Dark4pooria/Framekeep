// What the installer and uninstaller do to the PC. No windows here: see SetupWindow.cs.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
using System.Threading;
using Microsoft.Win32;

namespace FramekeepSetup
{
    /// <summary>A problem the person can do something about. The message is shown as it is.</summary>
    class Problem : Exception
    {
        public Problem(string message) : base(message) { }
    }

    static class Product
    {
        public const string Name = "Framekeep";
        const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\" + Name;
        const string List = "installed-files.txt"; // what we put there, so that nothing else is ever removed
        const string Downloader = @"bin\yt-dlp.exe"; // updates itself, so the installed one can be newer than ours
        static readonly string[] Programs = { Name, "yt-dlp", "ffmpeg", "deno" };

        public static readonly string Version = Assembly.GetExecutingAssembly().GetName().Version.ToString(3);
        public static readonly string UsualFolder = Path.Combine(Folder(Environment.SpecialFolder.LocalApplicationData), "Programs", Name);
        static readonly string DataFolder = Path.Combine(Folder(Environment.SpecialFolder.LocalApplicationData), Name);
        static readonly string StartLink = Path.Combine(Folder(Environment.SpecialFolder.Programs), Name + ".lnk");
        static readonly string DesktopLink = Path.Combine(Folder(Environment.SpecialFolder.DesktopDirectory), Name + ".lnk");

        static string Folder(Environment.SpecialFolder which) { return Environment.GetFolderPath(which); }
        public static bool OnDesktop { get { return File.Exists(DesktopLink); } }
        public static string Exe(string folder) { return Path.Combine(folder, Name + ".exe"); }

        // The program itself, as a zip inside this file. The uninstaller is the same code without it.
        static Stream OpenPayload() { return Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"); }
        public static bool HasPayload { get { using (var s = OpenPayload()) return s != null; } }
        public static long Size
        {
            get { using (var zip = new ZipArchive(OpenPayload())) return zip.Entries.Sum(e => e.Length); }
        }

        /// <summary>Where it's installed now, or null. The version goes in the second value.</summary>
        public static string Installed(out string version)
        {
            version = "";
            using (var key = Registry.CurrentUser.OpenSubKey(Key))
            {
                if (key == null) return null;
                var folder = key.GetValue("InstallLocation") as string;
                version = key.GetValue("DisplayVersion") as string ?? "";
                return !string.IsNullOrEmpty(folder) && File.Exists(Path.Combine(folder, List)) ? folder : null;
            }
        }

        /// <summary>Turn a picked folder into one of our own, so files are never mixed with someone's documents.</summary>
        public static string FolderInside(string picked)
        {
            picked = Path.GetFullPath(picked);
            var last = Path.GetFileName(picked.TrimEnd('\\'));
            return string.Equals(last, Name, StringComparison.OrdinalIgnoreCase) ? picked : Path.Combine(picked, Name);
        }

        public static void Check(string folder)
        {
            if (folder.StartsWith(@"\\")) throw new Problem("Choose a folder on this PC, not on the network.");
            if (Directory.Exists(folder) && !File.Exists(Path.Combine(folder, List)) && Directory.EnumerateFileSystemEntries(folder).Any())
                throw new Problem("There are already other files in " + folder + ". Choose a different folder.");
            var drive = new DriveInfo(Path.GetPathRoot(folder));
            if (!drive.IsReady) throw new Problem("Drive " + drive.Name.TrimEnd('\\') + " isn’t ready. Choose a different folder.");
            if (drive.AvailableFreeSpace < Size + 50000000)
                throw new Problem(string.Format("Framekeep needs {0:N0} MB, and drive {1} has {2:N0} MB free. Free some space, or choose a folder on another drive.",
                    Size / 1e6 + 50, drive.Name.TrimEnd('\\'), drive.AvailableFreeSpace / 1e6));
        }

        /// <summary>Whether this folder can be changed without Windows asking for permission. Program Files can't.</summary>
        public static bool CanChange(string folder)
        {
            while (!Directory.Exists(folder)) folder = Path.GetDirectoryName(folder);
            var probe = Path.Combine(folder, ".framekeep-" + Guid.NewGuid().ToString("N"));
            try { Directory.CreateDirectory(probe); }
            catch (UnauthorizedAccessException) { return false; }
            Quietly(() => Directory.Delete(probe));
            return true;
        }

        static void NeedsChanging(string folder)
        {
            if (!CanChange(folder)) throw new Problem("Windows only lets an administrator change " + folder + ".");
        }

        [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(int access, bool inherit, int id);
        [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr process, int form, StringBuilder path, ref int size);

        /// <summary>Where a program was started from. Unlike Process.MainModule, also when it runs as administrator.</summary>
        static string PathOf(Process process)
        {
            var handle = OpenProcess(0x1000, false, process.Id);
            if (handle == IntPtr.Zero) return null; // it just closed
            try
            {
                var path = new StringBuilder(1024);
                int size = path.Capacity;
                return QueryFullProcessImageName(handle, 0, path, ref size) ? path.ToString() : null;
            }
            finally { CloseHandle(handle); }
        }

        /// <summary>The program, or its tools, running from this folder.</summary>
        public static List<Process> Running(string folder)
        {
            return Programs.SelectMany(Process.GetProcessesByName).Where(p =>
            {
                var path = PathOf(p);
                return path != null && IsInside(folder, path);
            }).ToList();
        }

        static bool IsInside(string folder, string path)
        {
            return Path.GetFullPath(path).StartsWith(Path.GetFullPath(folder).TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase);
        }

        static string Within(string folder, string relative)
        {
            var path = Path.GetFullPath(Path.Combine(folder, relative.Replace('/', '\\')));
            if (!IsInside(folder, path)) throw new InvalidDataException("A file name points outside the folder: " + relative);
            return path;
        }

        static List<string> ReadList(string folder)
        {
            var file = Path.Combine(folder, List);
            return File.Exists(file) ? File.ReadAllLines(file).Where(l => l.Trim() != "").ToList() : new List<string>();
        }

        /// <summary>Unpack everything beside the old files first, so cancelling or failing leaves them as they were.</summary>
        public static void Install(string folder, bool desktop, Action<double> progress, CancellationToken cancel)
        {
            Check(folder);
            NeedsChanging(folder);
            if (Running(folder).Count > 0) throw new Problem("Framekeep is still open. Close it, then try again.");
            bool isNew = !Directory.Exists(folder);
            var stage = Path.Combine(folder, ".installing-" + Guid.NewGuid().ToString("N"));
            try
            {
                Directory.CreateDirectory(stage);
                var files = new List<string>();
                long done = 0, total = Size;
                using (var zip = new ZipArchive(OpenPayload()))
                    foreach (var entry in zip.Entries.Where(e => !e.FullName.EndsWith("/") && !e.FullName.EndsWith("\\")))
                    {
                        var name = entry.FullName.Replace('/', '\\');
                        var path = Within(stage, name);
                        Directory.CreateDirectory(Path.GetDirectoryName(path));
                        using (var from = entry.Open())
                        using (var to = File.Create(path))
                        {
                            var buffer = new byte[1 << 18];
                            for (int n; (n = from.Read(buffer, 0, buffer.Length)) > 0; progress(0.97 * (done += n) / total))
                            {
                                cancel.ThrowIfCancellationRequested();
                                to.Write(buffer, 0, n);
                            }
                        }
                        files.Add(name);
                    }
                cancel.ThrowIfCancellationRequested();
                Replace(folder, stage, files);
                progress(0.99);
                AddToWindows(folder, desktop, total);
                progress(1);
            }
            finally
            {
                Quietly(() => { if (Directory.Exists(stage)) Directory.Delete(stage, true); });
                if (isNew) Quietly(() => Directory.Delete(folder)); // only works while it's empty
            }
        }

        static void Replace(string folder, string stage, List<string> files)
        {
            var old = ReadList(folder);
            File.WriteAllLines(Path.Combine(folder, List), old.Union(files, StringComparer.OrdinalIgnoreCase));
            foreach (var name in files)
            {
                string from = Within(stage, name), to = Within(folder, name);
                if (string.Equals(name, Downloader, StringComparison.OrdinalIgnoreCase) && IsNewer(to, from)) continue;
                Directory.CreateDirectory(Path.GetDirectoryName(to));
                Delete(to);
                File.Move(from, to);
            }
            foreach (var name in old.Except(files, StringComparer.OrdinalIgnoreCase)) Delete(Within(folder, name));
            RemoveEmptyFolders(folder, old);
            File.WriteAllLines(Path.Combine(folder, List), files);
        }

        static bool IsNewer(string there, string ours)
        {
            Version a, b;
            return File.Exists(there) && System.Version.TryParse(FileVersionInfo.GetVersionInfo(there).FileVersion, out a)
                && System.Version.TryParse(FileVersionInfo.GetVersionInfo(ours).FileVersion, out b) && a > b;
        }

        static void Delete(string path)
        {
            if (!File.Exists(path)) return;
            try
            {
                File.SetAttributes(path, FileAttributes.Normal);
                File.Delete(path);
            }
            catch (Exception e)
            {
                if (e is IOException || e is UnauthorizedAccessException)
                    throw new Problem("Another program is using " + Path.GetFileName(path) + ". Close Framekeep and try again.");
                throw;
            }
        }

        static void RemoveEmptyFolders(string folder, IEnumerable<string> files)
        {
            var folders = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var name in files)
                for (var dir = Path.GetDirectoryName(name); !string.IsNullOrEmpty(dir); dir = Path.GetDirectoryName(dir)) folders.Add(dir);
            foreach (var dir in folders.OrderByDescending(d => d.Length).Select(d => Within(folder, d)))
                Quietly(() => { if (Directory.Exists(dir) && !Directory.EnumerateFileSystemEntries(dir).Any()) Directory.Delete(dir); });
        }

        static void AddToWindows(string folder, bool desktop, long size)
        {
            string exe = Exe(folder), remove = Path.Combine(folder, "Uninstall.exe");
            Link.Create(StartLink, exe, folder);
            if (desktop) Link.Create(DesktopLink, exe, folder);
            using (var key = Registry.CurrentUser.CreateSubKey(Key))
            {
                key.SetValue("DisplayName", Name);
                key.SetValue("DisplayVersion", Version);
                key.SetValue("DisplayIcon", exe);
                key.SetValue("Publisher", Name);
                key.SetValue("InstallLocation", folder);
                key.SetValue("InstallDate", DateTime.Now.ToString("yyyyMMdd"));
                key.SetValue("UninstallString", "\"" + remove + "\"");
                key.SetValue("QuietUninstallString", "\"" + remove + "\" /silent");
                key.SetValue("EstimatedSize", (int)(size / 1024), RegistryValueKind.DWord);
                key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            }
        }

        /// <summary>Remove only what was installed. Videos and anything else in the folder stay. True if there were settings to delete, and they are gone.</summary>
        public static bool Uninstall(string folder, bool settings, Action<double> progress)
        {
            NeedsChanging(folder);
            if (Running(folder).Count > 0) throw new Problem("Framekeep is still open. Close it, then try again.");
            var files = ReadList(folder);
            if (files.Count > 0)
            {
                files.Add(Downloader + ".old"); // left by the downloader when it updates itself
                for (int i = 0; i < files.Count; i++)
                {
                    Delete(Within(folder, files[i]));
                    progress(0.95 * (i + 1) / files.Count);
                }
                Delete(Path.Combine(folder, List));
                RemoveEmptyFolders(folder, files);
                Quietly(() => Directory.Delete(folder)); // only works if nothing else is in it
            }
            foreach (var link in new[] { StartLink, DesktopLink })
                Quietly(() => { if (File.Exists(link) && IsInside(folder, Link.Target(link))) File.Delete(link); });
            string version, current = Installed(out version);
            if (current == null || string.Equals(current, folder, StringComparison.OrdinalIgnoreCase)) Registry.CurrentUser.DeleteSubKeyTree(Key, false);
            RemoveTemporary();
            bool removed = settings && RemoveSettings();
            progress(1);
            return removed;
        }

        /// <summary>These always go. After a crash, a readable copy of a sign-in can be among them.</summary>
        static void RemoveTemporary()
        {
            if (!Directory.Exists(DataFolder)) return;
            foreach (var pattern in new[] { "session-*.new", "settings.new", "edit.new" }) // half saved
                foreach (var file in Directory.GetFiles(DataFolder, pattern)) Delete(file);
            foreach (var temporary in new[] { Path.Combine(DataFolder, "jobs"), Path.Combine(DataFolder, "update") })
                Quietly(() => { if (Directory.Exists(temporary)) Directory.Delete(temporary, true); });
            Quietly(() => // browsers of sign-ins that were never finished, or that were signed out
            {
                string browsers = Path.Combine(DataFolder, "youtube"), note = Path.Combine(browsers, "sign-in.json");
                var kept = File.Exists(note) ? File.ReadAllText(note) : "";
                if (!Directory.Exists(browsers)) return;
                foreach (var browser in Directory.GetDirectories(browsers).Where(b => !kept.Contains(Path.GetFileName(b))))
                    Quietly(() => Directory.Delete(browser, true));
            });
        }

        /// <summary>False if there were none, as when an administrator removes the program for someone else.</summary>
        static bool RemoveSettings()
        {
            if (!Directory.Exists(DataFolder)) return false;
            foreach (var pattern in new[] { "session-*.bin", "settings.json", "edit.json" })
                foreach (var file in Directory.GetFiles(DataFolder, pattern)) Delete(file);
            var browser = Path.Combine(DataFolder, "youtube"); // the one that stays signed in
            for (int i = 0; i < 40 && Directory.Exists(browser); i++) // its engine closes a moment after Framekeep does
            {
                if (i > 0) System.Threading.Thread.Sleep(250);
                Quietly(() => Directory.Delete(browser, true));
            }
            if (Directory.Exists(browser)) throw new Problem("The YouTube sign-in is still in use. Restart the PC, then delete this folder: " + browser);
            Quietly(() => Directory.Delete(DataFolder));
            return true;
        }

        static void Quietly(Action work)
        {
            try { work(); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

    /// <summary>Windows shortcuts.</summary>
    static class Link
    {
        [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
        class ShellLink { }

        [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
        interface IShellLinkW
        {
            void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int size, IntPtr data, uint flags);
            void GetIDList(out IntPtr list);
            void SetIDList(IntPtr list);
            void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int size);
            void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
            void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder folder, int size);
            void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string folder);
            void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder arguments, int size);
            void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string arguments);
            void GetHotkey(out short key);
            void SetHotkey(short key);
            void GetShowCmd(out int show);
            void SetShowCmd(int show);
            void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int size, out int index);
            void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string file, int index);
            void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
            void Resolve(IntPtr window, uint flags);
            void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
        }

        public static void Create(string link, string target, string folder)
        {
            var shell = (IShellLinkW)new ShellLink();
            shell.SetPath(target);
            shell.SetWorkingDirectory(folder);
            shell.SetDescription("Save videos from the web");
            Directory.CreateDirectory(Path.GetDirectoryName(link));
            ((IPersistFile)shell).Save(link, true);
        }

        public static string Target(string link)
        {
            var shell = (IShellLinkW)new ShellLink();
            ((IPersistFile)shell).Load(link, 0);
            var path = new StringBuilder(1024);
            shell.GetPath(path, path.Capacity, IntPtr.Zero, 4); // 4: exactly as saved
            return path.Length > 0 ? path.ToString() : link;
        }
    }
}

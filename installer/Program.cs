// FramekeepSetup.exe installs. The same code without the program inside it is Uninstall.exe.
//   /silent          no window: exit code 0 means it worked
//   /dir=FOLDER      install here; "/dir=C:\My folder" if it has spaces
//   /nodesktop       no desktop shortcut
//   /settings        when removing: delete the settings and sign-ins too
//   /now             start at once, as the window does when it starts itself again as administrator
//   /open            when it's done, open Framekeep and close. Framekeep updates itself with /now /open /wait=ITS-PROCESS
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Threading;
using System.Windows;

namespace FramekeepSetup
{
    static class Program
    {
        [DllImport("kernel32.dll")] static extern bool SetDefaultDllDirectories(uint flags);

        static string[] arguments;
        static bool Has(string name) { return arguments.Contains("/" + name, StringComparer.OrdinalIgnoreCase); }
        static string Value(string name)
        {
            var start = "/" + name + "=";
            var found = arguments.FirstOrDefault(a => a.StartsWith(start, StringComparison.OrdinalIgnoreCase));
            return found == null ? null : found.Substring(start.Length).Trim('"');
        }

        public static bool OpenWhenDone { get { return Has("open"); } }

        static bool Known(string argument)
        {
            return new[] { "/silent", "/nodesktop", "/settings", "/now", "/open" }.Contains(argument, StringComparer.OrdinalIgnoreCase)
                || new[] { "/dir=", "/from=", "/wait=" }.Any(start => argument.StartsWith(start, StringComparison.OrdinalIgnoreCase));
        }

        static int Fail(string message)
        {
            if (!Has("silent")) MessageBox.Show(message, "Framekeep Setup", MessageBoxButton.OK, MessageBoxImage.Error);
            Console.Error.WriteLine(message);
            return 1;
        }

        [STAThread]
        static int Main(string[] args)
        {
            SetDefaultDllDirectories(0x800); // only Windows' own libraries, never ones lying beside this file in Downloads
            arguments = args;
            var odd = args.FirstOrDefault(a => !Known(a)); // without this, an unquoted C:\My folder would install into C:\My
            if (odd != null) return Fail("Framekeep Setup doesn’t know the option " + odd + ". A folder with spaces in its name needs quotes, like \"/dir=C:\\My folder\".");
            bool installing = Product.HasPayload;
            var here = Path.GetDirectoryName(ThisFile);
            WaitFor(Value("wait"));
            if (!installing && Value("from") == null) return RunFromElsewhere(here);

            bool first;
            using (new Mutex(true, @"Local\Framekeep-setup", out first))
            {
                try
                {
                    if (!first) return 2; // one at a time
                    var folder = installing ? Value("dir") : Value("from");
                    if (folder != null) folder = Path.GetFullPath(folder);
                    if (!Has("silent")) return new Application().Run(new SetupWindow(installing, folder, !Has("nodesktop"), Has("settings"), Has("now")).Window);

                    string version;
                    if (installing) Product.Install(folder ?? Product.Installed(out version) ?? Product.UsualFolder, !Has("nodesktop"), p => { }, CancellationToken.None);
                    else Product.Uninstall(folder, Has("settings"), p => { });
                    return 0;
                }
                catch (Exception e) { return Fail(e.Message); }
                finally { if (!installing && first) RemoveThisCopy(here); }
            }
        }

        static void WaitFor(string id)
        {
            int number;
            if (!int.TryParse(id, out number)) return;
            try { Process.GetProcessById(number).WaitForExit(10000); }
            catch (ArgumentException) { } // it has already gone
        }

        static string ThisFile { get { return Process.GetCurrentProcess().MainModule.FileName; } }

        public static bool IsAdministrator
        {
            get { using (var me = WindowsIdentity.GetCurrent()) return new WindowsPrincipal(me).IsInRole(WindowsBuiltInRole.Administrator); }
        }

        /// <summary>Do the work in a new copy that Windows has given permission to change this folder. False if the person said no.</summary>
        public static bool StartAsAdministrator(bool installing, string folder, bool choice)
        {
            var file = installing ? ThisFile : Path.Combine(folder, "Uninstall.exe"); // the protected one, not our copy in a folder anyone can change
            var options = string.Format("/now /wait={0}", Process.GetCurrentProcess().Id);
            if (installing) options += string.Format(" \"/dir={0}\"", folder) + (choice ? "" : " /nodesktop") + (OpenWhenDone ? " /open" : "");
            else if (choice) options += " /settings";
            try { Process.Start(new ProcessStartInfo(file, options) { Verb = "runas", UseShellExecute = true }); }
            catch (Win32Exception e) { if (e.NativeErrorCode == 1223) return false; throw; }
            return true;
        }

        /// <summary>A program can't delete its own file, so the uninstaller works from a temporary copy.</summary>
        static int RunFromElsewhere(string folder)
        {
            // As administrator, not in the person's own Temp, where any program could swap the copy.
            var temp = IsAdministrator ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "Temp") : Path.GetTempPath();
            var temporary = Path.Combine(temp, "framekeep-uninstall-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(temporary);
            var copy = Path.Combine(temporary, "Uninstall.exe");
            File.Copy(ThisFile, copy);
            var pass = string.Join(" ", arguments.Where(a => !a.Contains("=")));
            Process.Start(new ProcessStartInfo(copy, string.Format("/from=\"{0}\" /wait={1} {2}", folder.TrimEnd('\\'), Process.GetCurrentProcess().Id, pass))
                { UseShellExecute = false, WorkingDirectory = Path.GetTempPath() });
            return 0;
        }

        static void RemoveThisCopy(string folder)
        {
            if (!Path.GetFileName(folder).StartsWith("framekeep-uninstall-")) return;
            var cmd = Path.Combine(Environment.SystemDirectory, "cmd.exe");
            Process.Start(new ProcessStartInfo(cmd, "/d /c ping -n 3 127.0.0.1 >nul & rd /s /q \"" + folder + "\"")
                { UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Path.GetTempPath() });
        }
    }
}

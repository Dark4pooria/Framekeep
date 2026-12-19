// FramekeepSetup.exe installs. The same code without the program inside it is Uninstall.exe.
//   /silent          no window: exit code 0 means it worked
//   /dir=FOLDER      install here; "/dir=C:\My folder" if it has spaces
//   /nodesktop       no desktop shortcut
//   /settings        when removing: delete the settings and sign-ins too
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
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

        static bool Known(string argument)
        {
            return new[] { "/silent", "/nodesktop", "/settings" }.Contains(argument, StringComparer.OrdinalIgnoreCase)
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
            var here = Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
            if (!installing && Value("from") == null) return RunFromElsewhere(here);

            bool first;
            using (new Mutex(true, @"Local\Framekeep-setup", out first))
            {
                try
                {
                    if (!first) return 2; // one at a time
                    WaitFor(Value("wait"));
                    var folder = installing ? Value("dir") : Value("from");
                    if (folder != null) folder = Path.GetFullPath(folder);
                    if (!Has("silent")) return new Application().Run(new SetupWindow(installing, folder, !Has("nodesktop")).Window);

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

        /// <summary>A program can't delete its own file, so the uninstaller works from a temporary copy.</summary>
        static int RunFromElsewhere(string folder)
        {
            var temporary = Path.Combine(Path.GetTempPath(), "framekeep-uninstall-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(temporary);
            var copy = Path.Combine(temporary, "Uninstall.exe");
            File.Copy(Process.GetCurrentProcess().MainModule.FileName, copy);
            var pass = string.Join(" ", arguments.Where(a => a.Equals("/silent", StringComparison.OrdinalIgnoreCase) || a.Equals("/settings", StringComparison.OrdinalIgnoreCase)));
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

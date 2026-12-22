// The window: one layout whose words and buttons change as the work goes along.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media.Animation;
using System.Windows.Shell;

namespace FramekeepSetup
{
    class SetupWindow
    {
        public readonly Window Window;
        readonly Reel reel = new Reel();
        readonly Grid words;
        readonly TextBlock headline, body, percent, folderText, room;
        readonly Border place;
        readonly CheckBox choice;
        readonly Button first, second;
        readonly bool installing, updating;
        readonly string installedVersion = "";
        string folder;
        Action onFirst, onSecond;
        CancellationTokenSource stopping; // set while working
        bool closeWhenStopped;
        int lastShown;

        T Find<T>(string name) where T : class { return (T)Window.FindName(name); }

        public SetupWindow(bool installing, string folder, bool desktop, bool settings, bool now)
        {
            this.installing = installing;
            using (var xaml = Assembly.GetExecutingAssembly().GetManifestResourceStream("window.xaml")) Window = (Window)XamlReader.Load(xaml);
            words = Find<Grid>("Words");
            headline = Find<TextBlock>("Headline");
            body = Find<TextBlock>("Body");
            percent = Find<TextBlock>("Percent");
            folderText = Find<TextBlock>("FolderText");
            room = Find<TextBlock>("Room");
            place = Find<Border>("Place");
            choice = Find<CheckBox>("Choice");
            first = Find<Button>("First");
            second = Find<Button>("Second");
            Find<Border>("ReelHost").Child = reel;

            Window.Title = installing ? "Framekeep Setup" : "Remove Framekeep";
            Window.TaskbarItemInfo = new TaskbarItemInfo();
            Find<Button>("Minimise").Click += delegate { Window.WindowState = WindowState.Minimized; };
            Find<Button>("CloseWindow").Click += delegate { Window.Close(); };
            Find<Button>("Change").Click += delegate { ChangeFolder(); };
            first.Click += delegate { onFirst(); };
            second.Click += delegate { onSecond(); };
            Window.Closing += Closing;
            Window.SourceInitialized += delegate { RoundCorners(); };
            Window.ContentRendered += delegate { first.Focus(); if (now) onFirst(); };

            var current = installing ? Product.Installed(out installedVersion) : null;
            updating = current != null;
            this.folder = folder ?? current ?? Product.UsualFolder;
            choice.IsChecked = installing ? desktop && (now && !Program.OpenWhenDone || !updating || Product.OnDesktop) : settings; // updating doesn't bring back a deleted shortcut
            if (installing) AskInstall(); else AskRemove();
        }

        /* Screens */

        void Say(string title, string text, string firstLabel, Action firstDoes, string secondLabel, Action secondDoes, bool options = false)
        {
            headline.Text = title;
            body.Text = text;
            percent.Text = "";
            SetButton(first, firstLabel);
            SetButton(second, secondLabel);
            onFirst = firstDoes;
            onSecond = secondDoes;
            place.Visibility = options && installing && !updating ? Visibility.Visible : Visibility.Collapsed;
            choice.Visibility = options ? Visibility.Visible : Visibility.Collapsed;
            if (!Window.IsLoaded) return;
            words.BeginAnimation(UIElement.OpacityProperty, new DoubleAnimation(Motion ? 0 : 1, 1, Time(220)));
            (firstLabel == null ? second : first).Focus();
        }

        static void SetButton(Button button, string label)
        {
            button.Content = label;
            button.Visibility = label == null ? Visibility.Collapsed : Visibility.Visible;
        }

        void AskInstall()
        {
            choice.Content = "Add a shortcut to the desktop";
            folderText.Text = folder;
            folderText.ToolTip = folder;
            room.Text = string.Format("{0:N0} MB", Product.Size / 1e6);
            const string Kept = " Your settings, sign-ins and videos stay as they are.";
            if (!updating)
                Say("Install Framekeep", "Save videos from over a thousand sites, with the subtitles built in if you want them.", "Install", StartInstall, null, null, true);
            else if (installedVersion == Product.Version)
                Say("Repair Framekeep", "Version " + installedVersion + " is already installed. This puts all its files back as new." + Kept, "Repair", StartInstall, null, null, true);
            else
                Say("Update Framekeep", "This replaces version " + installedVersion + " with version " + Product.Version + "." + Kept, "Update", StartInstall, null, null, true);
        }

        void AskRemove()
        {
            choice.Content = "Also delete my settings and sign-ins";
            Say("Remove Framekeep?", "The videos you’ve saved stay where they are.", "Remove", StartRemove, "Cancel", Window.Close, true);
        }

        async void StartInstall()
        {
            try { Product.Check(folder); }
            catch (Problem e) { Failed("Framekeep can’t go there", e.Message); return; }
            if (NeedsPermission() || StillOpen(StartInstall)) return;
            bool desktop = choice.IsChecked == true;
            await Work(updating ? "Updating Framekeep" : "Installing Framekeep", () => Product.Install(folder, desktop, Report, stopping.Token), () =>
            {
                if (Program.OpenWhenDone) OpenApp();
                else Say(updating ? "Framekeep is up to date" : "Framekeep is installed",
                    desktop ? "Open it now, or later from the Start menu or your desktop." : "Open it now, or later from the Start menu.",
                    "Open Framekeep", OpenApp, "Close", Window.Close);
            });
        }

        async void StartRemove()
        {
            if (NeedsPermission() || StillOpen(StartRemove)) return;
            bool settings = choice.IsChecked == true, removed = false;
            await Work("Removing Framekeep", () => removed = Product.Uninstall(folder, settings, p => Report(1 - p)), () =>
                Say("Framekeep is removed", (!settings ? "" : removed ? "Its settings and sign-ins are gone too. " : "This Windows account had no settings or sign-ins to delete. ") + "Your videos are still where you saved them.", "Close", Window.Close, null, null));
        }

        /// <summary>For a protected folder, such as Program Files: Windows asks, and a copy with permission takes over.</summary>
        bool NeedsPermission()
        {
            if (Program.IsAdministrator || Product.CanChange(folder)) return false;
            if (Program.StartAsAdministrator(installing, folder, choice.IsChecked == true)) Window.Close();
            else Failed("Windows needs your permission", "Only an administrator can change " + folder + ". Press Back to try again, and choose Yes when Windows asks"
                + (installing && !updating ? ", or choose a different folder." : "."));
            return true;
        }

        /// <summary>Its files can't be replaced while it's open, so offer to close it.</summary>
        bool StillOpen(Action again)
        {
            if (Product.Running(folder).Count == 0) return false;
            Say("Framekeep is open", "It has to close first. If videos are still downloading, it asks before stopping them.", "Close it and continue", async () =>
            {
                first.IsEnabled = false;
                foreach (var process in Product.Running(folder)) process.CloseMainWindow();
                for (int i = 0; i < 40 && Product.Running(folder).Count > 0; i++) await Task.Delay(250);
                first.IsEnabled = true;
                again(); // comes back here if it's still open
            }, "Back", Start);
            return true;
        }

        void Start()
        {
            if (installing) AskInstall(); else AskRemove();
        }

        void Failed(string title, string text)
        {
            Say(title, text, "Back", Start, "Close", Window.Close);
        }

        /* Doing the work */

        async Task Work(string title, Action work, Action finished)
        {
            stopping = new CancellationTokenSource();
            Say(title, "This takes a few seconds.", null, null, installing ? "Cancel" : null, Stop);
            Window.TaskbarItemInfo.ProgressState = TaskbarItemProgressState.Normal;
            Animate(Reel.HeadProperty, 1, 150);
            if (installing)
            {
                Show(0);
                Animate(Reel.ShownProperty, 0, 550); // rewind the film
                if (Motion) await Task.Delay(550);
            }
            string problem = null;
            bool cancelled = false;
            try { await Task.Run(work); }
            catch (OperationCanceledException) { cancelled = true; }
            catch (Exception e) { problem = e.Message; }
            stopping = null;
            if (closeWhenStopped) { Window.Close(); return; }

            bool worked = !cancelled && problem == null;
            if (worked && Motion) await Task.Delay(260); // let the last stripes arrive
            Animate(Reel.HeadProperty, 0, 250);
            if (!worked) Animate(Reel.ShownProperty, 1, 400);
            Window.TaskbarItemInfo.ProgressState = TaskbarItemProgressState.None;
            if (worked) finished();
            else if (cancelled) AskInstall();
            else Failed(installing ? "Framekeep wasn’t installed" : "Framekeep wasn’t removed", problem);
        }

        /// <summary>Called from the working thread, far more often than anyone can see.</summary>
        void Report(double part)
        {
            int now = Environment.TickCount;
            if (part > 0 && part < 1 && now - lastShown < 40) return;
            lastShown = now;
            Window.Dispatcher.BeginInvoke(new Action(() =>
            {
                if (stopping != null) Show(part);
                Animate(Reel.ShownProperty, part, 200);
            }));
        }

        void Show(double part)
        {
            if (installing) percent.Text = Math.Floor(part * 100) + "%";
            Window.TaskbarItemInfo.ProgressValue = part;
        }

        void Stop()
        {
            if (stopping == null) return;
            SetButton(second, null);
            body.Text = "Cancelling…";
            stopping.Cancel();
        }

        void Closing(object sender, CancelEventArgs e)
        {
            if (stopping == null) return;
            e.Cancel = true; // finish or tidy up first
            closeWhenStopped = true;
            if (installing) Stop();
        }

        void OpenApp()
        {
            // Through Explorer, so that Framekeep never gets administrator rights from the installer.
            Process.Start(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe"), "\"" + Product.Exe(folder) + "\"");
            Window.Close();
        }

        void ChangeFolder()
        {
            var picked = FolderPicker.Ask(Window, folder);
            if (picked == null) return;
            folder = Product.FolderInside(picked);
            folderText.Text = folder;
            folderText.ToolTip = folder;
        }

        /* Looks */

        static bool Motion { get { return SystemParameters.ClientAreaAnimation; } } // off in Windows' accessibility settings
        static Duration Time(int ms) { return new Duration(TimeSpan.FromMilliseconds(Motion ? ms : 0)); }

        void Animate(DependencyProperty what, double to, int ms)
        {
            reel.BeginAnimation(what, new DoubleAnimation(to, Time(ms)) { EasingFunction = ms > 250 ? new CubicEase { EasingMode = EasingMode.EaseInOut } : null });
        }

        [DllImport("dwmapi.dll")]
        static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);

        void RoundCorners()
        {
            var handle = new WindowInteropHelper(Window).Handle;
            int dark = 1, round = 2;
            DwmSetWindowAttribute(handle, 20, ref dark, 4);
            DwmSetWindowAttribute(handle, 33, ref round, 4);
        }
    }

    /// <summary>Windows' own folder picker.</summary>
    static class FolderPicker
    {
        [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")]
        class FileOpenDialog { }

        [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")]
        interface IShellItem
        {
            void BindToHandler(IntPtr context, ref Guid handler, ref Guid id, out IntPtr result);
            void GetParent(out IShellItem parent);
            void GetDisplayName(uint form, [MarshalAs(UnmanagedType.LPWStr)] out string name);
        }

        [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("42f85136-db7e-439c-85f1-e4075d135fc8")]
        interface IFileDialog
        {
            [PreserveSig] int Show(IntPtr owner);
            void SetFileTypes(uint count, IntPtr types);
            void SetFileTypeIndex(uint index);
            void GetFileTypeIndex(out uint index);
            void Advise(IntPtr events, out uint cookie);
            void Unadvise(uint cookie);
            void SetOptions(uint options);
            void GetOptions(out uint options);
            void SetDefaultFolder(IShellItem folder);
            void SetFolder(IShellItem folder);
            void GetFolder(out IShellItem folder);
            void GetCurrentSelection(out IShellItem item);
            void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
            void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string name);
            void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
            void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
            void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
            void GetResult(out IShellItem item);
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
        static extern void SHCreateItemFromParsingName(string path, IntPtr context, ref Guid id, out IShellItem item);

        public static string Ask(Window owner, string start)
        {
            var dialog = (IFileDialog)new FileOpenDialog();
            uint options;
            dialog.GetOptions(out options);
            dialog.SetOptions(options | 0x20 | 0x40); // folders only, and only real ones
            dialog.SetTitle("Where should Framekeep go?");
            while (start != null && !Directory.Exists(start)) start = Path.GetDirectoryName(start);
            if (start != null)
            {
                var id = typeof(IShellItem).GUID;
                IShellItem item;
                SHCreateItemFromParsingName(start, IntPtr.Zero, ref id, out item);
                dialog.SetFolder(item);
            }
            if (dialog.Show(new WindowInteropHelper(owner).Handle) != 0) return null; // closed without choosing
            IShellItem result;
            string path;
            dialog.GetResult(out result);
            result.GetDisplayName(0x80058000, out path);
            return path;
        }
    }
}

// Native Windows entry surface. IPC is confined to the parent process's pipes.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

sealed class WorkbenchWindow : Form
{
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    readonly WebView2 view = new WebView2();
    readonly Uri start;
    readonly string profile;
    bool stopping;
    bool english;
    bool offline;

    const string VersionLabel = @"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(?:[.-]?(?:dev|a|b|alpha|beta|rc)\.?[0-9]{1,6})?";
    static readonly Regex ProjectLink = new Regex(
        @"\Ahttps://github\.com/pengd215/BackdropCraft(?:/?|/releases(?:/tag/v?" + VersionLabel +
        @"|/download/v?" + VersionLabel + "/BackdropCraft-Setup-" + VersionLabel +
        @"-x64(?:-Full)?\.exe(?:\.sha256)?)?)\z");

    [STAThread]
    static int Main()
    {
        try {
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            var request = Decode(Console.ReadLine());
            using (var form = new WorkbenchWindow(request["url"], request["profile"])) {
                Application.Run(form);
                return form.offline ? 2 : 0;
            }
        } catch (Exception) { return 2; }
    }

    static Dictionary<string,string> Decode(string value)
    {
        return new JavaScriptSerializer().Deserialize<Dictionary<string,string>>(value);
    }

    WorkbenchWindow(string url, string data)
    {
        start = new Uri(url);
        if (start.Scheme != "http" || start.Host != "127.0.0.1" ||
            !start.Fragment.StartsWith("#bootstrap=") || !Path.IsPathRooted(data))
            throw new ArgumentException();
        profile = data;
        Text = "BackdropCraft";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        Size area = Screen.PrimaryScreen.WorkingArea.Size;
        Size = new Size(Math.Min(area.Width, 1380), Math.Min(area.Height, 920));
        MinimumSize = new Size(760, 540);
        BackColor = Color.FromArgb(244, 247, 252);
        view.Dock = DockStyle.Fill;
        Controls.Add(view);
        Shown += Initialize;
        FormClosing += ConfirmClose;
    }

    async void Initialize(object sender, EventArgs args)
    {
        Listen();
        try {
            var env = await CoreWebView2Environment.CreateAsync(null, profile);
            await view.EnsureCoreWebView2Async(env);
            var core = view.CoreWebView2;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.AreBrowserAcceleratorKeysEnabled = false;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.IsPasswordAutosaveEnabled = false;
            core.Settings.IsGeneralAutofillEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.NavigationStarting += (s, e) => {
                Uri next;
                e.Cancel = !Uri.TryCreate(e.Uri, UriKind.Absolute, out next) ||
                    next.GetLeftPart(UriPartial.Authority) != start.GetLeftPart(UriPartial.Authority);
            };
            core.NewWindowRequested += (s, e) => {
                e.Handled = true;
                if (!e.IsUserInitiated || !ProjectLink.IsMatch(e.Uri)) return;
                try {
                    System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(e.Uri) {
                        UseShellExecute = true
                    });
                } catch (System.ComponentModel.Win32Exception) {
                    MessageBox.Show(this, english ? "Please check the default browser." :
                        "无法打开链接，请检查系统默认浏览器。", Text);
                }
            };
            core.PermissionRequested += (s, e) => { e.State = CoreWebView2PermissionState.Deny; };
            core.WebMessageReceived += (s, e) => {
                Uri source;
                if (!Uri.TryCreate(e.Source, UriKind.Absolute, out source) ||
                    source.GetLeftPart(UriPartial.Authority) != start.GetLeftPart(UriPartial.Authority)) return;
                if (e.WebMessageAsJson == "\"locale:en\"") english = true;
                if (e.WebMessageAsJson == "\"locale:zh-CN\"") english = false;
            };
            core.Navigate(start.AbsoluteUri);
        } catch (Exception) {
            if (!stopping) { offline = true; stopping = true; Close(); }
        }
    }

    async void Listen()
    {
        try {
            while (!stopping) {
                var line = await Task.Run(() => Console.ReadLine());
                if (line == null || Decode(line)["action"] == "stop") break;
                if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                Show();
                Activate();
            }
        } catch (Exception) { }
        if (!IsDisposed) { stopping = true; Close(); }
    }

    void ConfirmClose(object sender, FormClosingEventArgs e)
    {
        if (stopping || e.CloseReason != CloseReason.UserClosing) return;
        var answer = MessageBox.Show(this, english ?
            "Exit BackdropCraft? Unsaved edits will be lost.\n\nYes: stop after the current image.\nNo: close this window and keep processing in the background.\nCancel: return to your work." :
            "要退出 BackdropCraft 吗？关闭窗口会丢失未提交的编辑。\n\n是　保存当前图片后停止服务\n否　关闭窗口，后台继续处理\n取消　返回工作台",
            Text, MessageBoxButtons.YesNoCancel, MessageBoxIcon.Question, MessageBoxDefaultButton.Button3);
        if (answer == DialogResult.Cancel) { e.Cancel = true; return; }
        stopping = true;
        Console.WriteLine(answer == DialogResult.Yes ? "exit" : "background");
        Console.Out.Flush();
    }
}

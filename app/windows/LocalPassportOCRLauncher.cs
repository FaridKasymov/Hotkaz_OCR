using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class LocalPassportOCRLauncher
{
    [STAThread]
    private static void Main()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(root, "ocr_tray.ps1");
        if (!File.Exists(script))
        {
            MessageBox.Show("Не найден файл ocr_tray.ps1. Распакуйте весь комплект программы в одну папку.", "Локальный OCR", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }

        try
        {
            ProcessStartInfo start = new ProcessStartInfo();
            start.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell\\v1.0\\powershell.exe");
            start.Arguments = "-NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + script + "\"";
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.WindowStyle = ProcessWindowStyle.Hidden;
            using (Process tray = Process.Start(start))
                if (tray == null) throw new InvalidOperationException("Windows не запустил приложение.");
        }
        catch (Exception ex)
        {
            MessageBox.Show("Не удалось запустить локальный OCR.\r\n" + ex.Message, "Локальный OCR", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}

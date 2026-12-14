using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class StartOCRLauncher
{
    [STAThread]
    private static void Main()
    {
        string appDirectory = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "app");
        string launcher = Path.Combine(appDirectory, "LocalPassportOCR.exe");
        if (!File.Exists(launcher))
        {
            MessageBox.Show("Не найдена папка app. Распакуйте ZIP целиком и запустите StartOCR.exe снова.",
                "Локальный OCR", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }

        try
        {
            ProcessStartInfo start = new ProcessStartInfo();
            start.FileName = launcher;
            start.WorkingDirectory = appDirectory;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            using (Process process = Process.Start(start))
                if (process == null) throw new InvalidOperationException("Windows не запустил приложение.");
        }
        catch (Exception ex)
        {
            MessageBox.Show("Не удалось запустить локальный OCR.\r\n" + ex.Message,
                "Локальный OCR", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}

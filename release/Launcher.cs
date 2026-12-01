using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("Local AI Input Workspace")]
[assembly: AssemblyVersion("1.0.0.1")]
[assembly: AssemblyInformationalVersion("1.0.0-rc.1")]

internal static class Launcher {
    // Include directories explicitly registered by the runtime for CUDA.
    private const uint LOAD_LIBRARY_SEARCH_DEFAULT_DIRS = 0x1000;
    [DllImport("python311.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int Py_Main(int argc, IntPtr argv);
    [DllImport("kernel32.dll")]
    private static extern bool SetDefaultDllDirectories(uint flags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBox(IntPtr window, string text, string title, uint flags);

    [STAThread]
    private static int Main(string[] args) {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string interpreter = Path.Combine(root, "python.exe");
        string entry = Path.Combine(root, "workspace.py");
        try {
            if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_DEFAULT_DIRS) || !File.Exists(interpreter) ||
                !File.Exists(entry) || !File.Exists(Path.Combine(root, "python311._pth")) ||
                !File.Exists(Path.Combine(root, "Lib", "encodings", "__init__.py")))
                throw new IOException();
            string[] options = { interpreter, "-I", "-B", entry };
            string[] arguments = new string[options.Length + args.Length];
            options.CopyTo(arguments, 0);
            args.CopyTo(arguments, options.Length);
            IntPtr[] strings = Array.ConvertAll(arguments, Marshal.StringToHGlobalUni);
            IntPtr argv = Marshal.AllocHGlobal(IntPtr.Size * strings.Length);
            try {
                Marshal.Copy(strings, 0, argv, strings.Length);
                return Py_Main(strings.Length, argv);
            } finally {
                Marshal.FreeHGlobal(argv);
                foreach (IntPtr value in strings) Marshal.FreeHGlobal(value);
            }
        } catch (Exception) {
            const string msg = "Workspace runtime is missing or damaged. Restore the complete release folder and verify its SHA-256 manifest.";
            if (Array.IndexOf(args, "--check-runtime") >= 0) Console.Error.WriteLine(msg);
            else MessageBox(IntPtr.Zero, msg, "Local AI Input Workspace", 0x10);
            return 2;
        }
    }
}

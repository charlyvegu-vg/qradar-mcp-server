"""Ventana de Windows que pide confirmar un cambio. Lee el texto de stdin y escribe "yes" solo si se pulsa Sí.

La abre confirm.py en un proceso aparte:  python -m qradar_mcp.confirm_window SEGUNDOS
"""

from __future__ import annotations

import ctypes
import sys

MB_YESNO, MB_ICONWARNING, MB_DEFBUTTON2 = 0x4, 0x30, 0x100  # "No" es el botón por defecto
MB_SETFOREGROUND, MB_TOPMOST = 0x10000, 0x40000
IDYES = 6


def main() -> None:
    text = sys.stdin.buffer.read().decode("utf-8")
    seconds = int(sys.argv[1])
    question = f"{text}\n\n¿Aplicar este cambio en QRadar?\n(Sin respuesta en {seconds // 60} minutos, no se hace nada.)"
    flags = MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST
    show = ctypes.windll.user32.MessageBoxTimeoutW
    show.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_ushort, ctypes.c_uint]
    if show(None, question, "QRadar MCP: confirmar cambio", flags, 0, seconds * 1000) == IDYES:
        print("yes")


if __name__ == "__main__":
    main()

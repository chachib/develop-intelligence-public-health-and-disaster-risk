# E-PHIM source modules

This repository contains updated E-PHIM password-recovery and DHIS2 integration
modules, a reference extract of the Flask route hooks, and focused regression
tests. It is **not** the complete E-PHIM application: `phi_app.py` /
`start_ephim_prod.py`, templates, the database, and the rest of the application
are not included.

## Apply updates and start from Windows PowerShell

Download or clone this repository, then run the following from PowerShell. The
script checks the updated Python modules, backs up any existing copies in the
local E-PHIM folder, installs the modules, and starts the host application.

```powershell
Set-Location "C:\path\to\this\repository"
.\Run-Ephim.ps1 -ProjectDir "C:\Users\SAbebe1\OneDrive - Jhpiego\Desktop\python\ethiopia_phi"
```

If script execution is blocked by the current policy, run it for this process:

```powershell
powershell -ExecutionPolicy Bypass -File .\Run-Ephim.ps1 `
  -ProjectDir "C:\Users\SAbebe1\OneDrive - Jhpiego\Desktop\python\ethiopia_phi"
```

The local E-PHIM folder must contain `start_ephim_prod.py` or `phi_app.py`, and
Python 3 must be available as `py` or `python`. Required application packages
must already be installed in that Python environment. Backups are written to
`.ephim-upgrade-backup\<timestamp>` under the local E-PHIM folder. The script
does not change the host app or its route hooks.

For this repository's focused regression tests:

```powershell
py -3 -m unittest discover -s tests -v
```

The route code in `phi_app_hooks_reference.py` is a reference excerpt, not a
standalone Flask application. Review and merge it into the corresponding host
app hooks when needed; this repository does not contain enough source to apply
or verify those changes automatically.

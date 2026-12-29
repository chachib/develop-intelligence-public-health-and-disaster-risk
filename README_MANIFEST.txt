E-PHIM source modules - updated snapshot
Generated: 2026-12-29

PARTIAL SOURCE BUNDLE:
This archive does not include the E-PHIM host application or its database.
The local application must contain start_ephim_prod.py or phi_app.py.
See README.md for PowerShell instructions and limitations.

Included files:
  README.md
  phi_password_reset.py
  phi_dhis2_sync.py
  static/ephim_welcome_auth.js
  phi_app_hooks_reference.py (reference excerpt; not a complete host app)
  Run-Ephim.ps1
  export_full_ephim_source.ps1
  tests/test_ephim_improvements.py
  tests/__init__.py

SHA-256 checksums:
  97e3934f9e7689d44a2cdf06d3be1c6e3928f7fd2e9b962599b5f501a7e7f32b  README.md (1,773 bytes)
  85f4408ed0f8fb33f2c93066f7bb80cde548e8724bc07d500a30397b6ccf4488  phi_password_reset.py (35,931 bytes)
  c2d0e5a10cee56e34dd0c1d50fb81780fa9563b155009b686978baf172092ea8  phi_dhis2_sync.py (63,977 bytes)
  cd75d6464d0281b87cb298901418137a8b314080d16bfa1d18ede138a1c8d969  static/ephim_welcome_auth.js (57,699 bytes)
  f421b58ff3b2ecf03100f100fd200f91e0a4e623fab8b7e93c08a286feaf479d  phi_app_hooks_reference.py (25,578 bytes)
  1c010e124fe5e73165b294e6d788e319250d829920d6ae5dd9e25ae42b00feec  Run-Ephim.ps1 (2,554 bytes)
  6be6322ec66d938e6ee81ae3c727c1b7126e320ba1c7c61c768ae821ec77e288  export_full_ephim_source.ps1 (2,297 bytes)
  ca32bb017abc494d5abeb18f223ca379d1ad7e3b4d2400d69570b76fcfd05fcc  tests/test_ephim_improvements.py (5,654 bytes)
  e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  tests/__init__.py (0 bytes)

To install the updated Python modules and start the local host app from
PowerShell, see README.md. The PowerShell runner backs up existing module files
before replacing them.

To export the COMPLETE local E-PHIM source tree (excluding databases, backups,
secrets, virtual environments, and caches):
  Set-Location <YOUR_ETHIOPIA_PHI_FOLDER>
  powershell -ExecutionPolicy Bypass -File .\export_full_ephim_source.ps1

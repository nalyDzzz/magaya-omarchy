# Magaya Explorer on Omarchy

Run Magaya Cloud Explorer in its own windows on Omarchy. FreeRDP connects to the Windows app hosted by Magaya. The launcher adds a desktop sign-in window, optional keyring login, clipboard sharing and local attachment handling on Hyprland through XWayland.

This **unofficial community project** requires an authorized Magaya Cloud account and an internet connection. **You can install and sign in entirely from Linux.** New installations discover Explorer when you sign in, with no Windows PC or exported connection file required.

## Quick start

### 1. Install on Omarchy

Open a terminal as your normal desktop user and run this command.

```sh
curl -fsSL https://raw.githubusercontent.com/nalyDzzz/magaya-omarchy/main/install.sh | sh
```

Press **Enter** to include the [attachment add-in](#open-pdfs-excel-workbooks-and-word-documents) or type **n** to skip it. The installer uses sudo for pacman and the system-wide add-in. Enter your Magaya password only in the desktop app.

**To update**, close Magaya and run the same command. Updates preserve your connection mode. If you already installed with a fixed Windows profile and want to switch to discovery, first forget your saved password in **Magaya Settings**, then run the following. The two modes have separate preferences and keyring entries.

```sh
curl -fsSL https://raw.githubusercontent.com/nalyDzzz/magaya-omarchy/main/install.sh | sh -s -- --cloud
```

The one-liner executes the [installer from the main branch](https://github.com/nalyDzzz/magaya-omarchy/blob/main/install.sh). It verifies the downloaded files against checksums in that script before running the build. To inspect a release first, download the [source ZIP](https://github.com/nalyDzzz/magaya-omarchy/releases/latest), extract it and run `bash install.sh --attachments` inside that folder. Omit `--attachments` for a local launcher-only install. Skipping the add-in leaves any previously installed copy in place.

### 2. Sign in

Open **Magaya Explorer** in the Omarchy application menu. Enter your full **Magaya Cloud** username in the form `NETWORKID.username@magayacloud.com` and your cloud password. The number before the first dot identifies your network. The launcher looks up your deployment and requests your published Explorer application at each sign-in. The launcher sends credentials to FreeRDP through a private pipe. No terminal is required. If prompted to download the Windows client update, press Escape.

**Remember password** also remembers the username. It saves the password in the desktop keyring for this account and connection mode. When the keyring is unlocked, anyone using your Linux session can open Magaya as you. On another machine or after changing modes, enter the password again.

To change the saved password, open **Magaya Settings**, enter the new password and click **Save settings**. To forget it, uncheck **Remember password** and save. Leave the password field blank and the checkbox checked to keep the current password when changing sharing options.

**Share clipboard** starts on and remembers your last choice. With it enabled, Omarchy and the remote Magaya session can read each other's clipboard. General RDP file clipboard transfer stays disabled. The graphical launcher handles attachment paste separately. Turn sharing off before signing in if you handle sensitive clipboard content. The settings apply to the next connection. VirtualBox host clipboard settings are independent.

## Open PDFs, Excel workbooks and Word documents

The optional add-in enables **View**, **Add…**, drag and drop, and file paste. If you skipped it, rerun the installer with `--attachments` and reconnect. The script builds the add-in locally and installs it at `/usr/lib/freerdp3/libmgview-client.so`.

Select a document in **Attachments** and click **View**. The launcher opens a temporary read-only copy using the default Linux app for its format. On a normal disconnect the launcher removes the session directory. The viewer may retain recent document history. Use **Export** to keep a copy. Changes to a local copy do not update a shipment.

| Format | Tested app in Omarchy |
| --- | --- |
| PDF | GNOME Papers |
| Excel workbook (.xlsx) | LibreOffice Calc |
| Word document (.docx) | LibreOffice Writer |

On Hyprland 0.57 the launcher tries to float and center just the Calc or Writer window for the temporary attachment. This keeps the shipment dialog from covering the document. It uses [Hyprland window dispatchers](https://wiki.hypr.land/0.57.0/configuring/core/dispatchers/) without changing your desktop configuration.

If you need Office viewers on a new installation, run `sudo pacman -S --needed libreoffice-fresh`. The **View and add attachments** switch in **Magaya Settings** lets the remote session open these file types without further confirmation. It defaults on when the add-in is installed. Changes apply on the next connection.

The launcher accepts transfers up to 64 MiB each. It checks PDF headers and the package structure of Office files. These checks do not guarantee a document is safe. Only open trusted attachments. Legacy .xls and .doc, macro-enabled and encrypted Office files are unsupported by **View**. For a different file type, try **Export**. If a workflow needs the original remote dialog, turn off local viewing, save and reconnect.

## Add a local attachment

Use the graphical launcher with **View and add attachments** enabled. You can leave **Attachment folder** off.

Open the intended record and select **Attachments**. You can now work directly in Magaya without a floating drop panel.

- **Drag** a file from Folio onto the attachment list. Check the full path and choose **Attach**. The whole active Magaya window can receive the drop while the tab is open. If no confirmation appears, select the file first and retry, or use **Add…**.
- **Paste** with **Share clipboard** enabled. Copy one file in Folio, click in the Magaya attachment list, press **Ctrl+V**, check the path, then select **Attach**. The shortcut uses FreeRDP's action script and `wl-paste` on Wayland. Ordinary text paste passes through.
- **Add…** opens the native Linux picker. Select a file and click **Attach** to send it.

Check the file appears in the intended record before switching records or retrying. Magaya can receive a file before you save a draft. Cancelling a draft does not guarantee the server discarded the upload. Use one nonempty local file up to 64 MiB at a time, with a Windows-compatible name that fits the client's Western European character set. Directories and symbolic links are rejected. Magaya may enforce additional limits.

The launcher holds the selected bytes in memory. Drops and pastes offer the base name and size. **Add…** returns a placeholder Windows path containing the base name. It sends the contents once Magaya requests the pending file on that same connection. Unanswered offers expire after 60 seconds. Switching attachment tabs clears pending offers. Remote commands cannot supply a local path for an upload.

## Export a copy

Enable **Attachment folder** in **Magaya Settings**, save and reconnect once. This gives the remote session read/write access to `~/Magaya-Exchange` only. Keep unrelated files out of this folder. Exported copies remain there until you move or delete them.

1. In **Attachments**, select a document and choose **Export**. With local viewing enabled, the tested workflow saves directly to the exchange folder and adds a number if the filename is already in use.
2. If you disabled local viewing or have no add-in, choose **This PC → Exchange on your computer** in the remote Save As dialog (the computer name varies). Keep the extension and click **Save** in the top level of that folder.
3. For supported documents, choose **Open** in the prompt or open **Magaya Attachments** from the Omarchy menu later.

## Troubleshooting

For a fixed profile only, the terminal version is available for troubleshooting with `python3 -I ~/.local/share/magaya-explorer/launcher.pyz`. For the tested account, leave `GatewayDomain` blank by pressing Enter and enter the cloud password at `GatewayPassword`. The username and routing values may appear in the local process list in this mode. Keep the terminal running until you close the session.

If the service requires a browser login, additional verification or a managed client that FreeRDP cannot complete, use Magaya's supported sign-in flow and check with your administrator. If certificate validation fails, verify the route and trust chain with support. Avoid repeated login attempts.

## VirtualBox display settings

In the test guest the Hyprland shell and XWayland each crashed when sharing accelerated buffers with VirtualBox. The following settings in `~/.config/hypr/hyprland.lua` after the bootstrap line fixed both after a guest reboot. These are specific to the VM and may reduce graphics performance. Try the normal graphics settings first on physical hardware.

```lua
hl.env("LIBGL_ALWAYS_SOFTWARE", "1")
hl.env("XWAYLAND_NO_GLAMOR", "1")
```

## Installed files

Before uninstalling or replacing a connection profile, forget any saved password in **Magaya Settings**. To uninstall, remove the following files. Keep or delete your exported documents separately.

- `~/.local/share/magaya-explorer/launcher.pyz` and `~/.local/share/magaya-explorer/mgdrop`
- `magaya-explorer.desktop`, `magaya-settings.desktop` and `magaya-attachments.desktop` under `~/.local/share/applications/`
- `~/.local/share/icons/hicolor/scalable/apps/magaya-explorer.svg`
- `~/.config/magaya-explorer/cloud.json` for discovery and `preferences.json` in that directory for fixed profiles (optional username and switches only)
- `/usr/lib/freerdp3/libmgview-client.so` (optional system add-in, remove with sudo after closing the session)

## Tested setup

On Omarchy 4.6.3 with FreeRDP 3.33.1 in VirtualBox, we tested keyring login, text paste, PDF and XLSX viewing, PDF export, drag and drop, file paste and the native **Add…** picker. Upload tests used an unsaved draft. Writer opened a sample DOCX through the local receiver. Live Word attachments, printing and email still need testing.

## Test before moving your workflow

1. Open a known record without changing it. Check dialogs, keyboard shortcuts, focus, scaling and reconnecting after sleep. Test each monitor you use.
2. For the graphical launcher, try copying harmless text both ways with **Share clipboard** enabled. In fixed-profile terminal mode all three integrations start off. Enable them individually by appending a flag to the terminal command.

   | Flag | What to test |
   | --- | --- |
   | `--clipboard` | Copy harmless text both ways. File clipboard transfer is disabled. |
   | `--exchange` | Import and export a disposable PDF through the writable `Exchange` drive, typically `\\tsclient\Exchange`. Only place files intended for the session in `~/Magaya-Exchange`. |
   | `--printers` | Request local printer redirection. Check print preview, then a test page or label for dimensions, margins and barcode quality. |

3. Verify the actual email workflow. The Windows installation includes a MAPI helper. This launcher has no local Outlook bridge. If Magaya needs that integration, test an approved alternative such as exporting a PDF and attaching it in your mail client.

## How it works

The launcher sends the numeric network ID to Magaya Cloud's HTTPS deployment lookup. It checks the returned network and domain before authenticating to RD Web using NTLM via `python-requests-ntlm`. It reads the application feed and fetches the published Explorer profile from that same origin. It does not follow HTTP redirects. The feed ticket and downloaded profile stay in memory. The launcher validates the application alias, gateway and routing fields before asking FreeRDP to connect. It never runs arbitrary RDP directives.

Live discovery matched all three routing values from a known working Windows profile on one deployment. This integration is unofficial. If your deployment requires browser-based sign-in, MFA or a different login format, check with your administrator. Avoid repeated attempts after a rejected login.

The local drop helper uses [Hyprland’s Xdnd proxy support](https://github.com/hyprwm/Hyprland/blob/v0.57.2/src/xwayland/Dnd.cpp). It registers an unmapped proxy on the active FreeRDP window for the lifetime of the Attachments tab. It requests the URI list on drag entry because waiting until release can return a stale clipboard path on Hyprland 0.57.2. Late responses are ignored. Confirm the displayed path before sending.

The optional add-in uses the [FreeRDP dynamic virtual channel API](https://github.com/FreeRDP/FreeRDP/blob/3.33.1/include/freerdp/dvc.h) to receive a subset of the Windows client's attachment messages. A private Unix socket connects the add-in to the launcher. The live test used file data streamed through RDP. The additional HTTPS Azure Blob download handler has only been tested with simulated responses. No vendor DLL is distributed. The channel protocol is unofficial and may change.

## Certificate verification

The gateway supplied the GoDaddy DV R1v1 certificate but the guest needed the R1-to-G2 cross-certificate to complete the chain. The launcher includes the two intermediate certificates from [GoDaddy's repository](https://certs.godaddy.com/repository/) and checks their published DER fingerprints. It combines them with the guest's current CA bundle in a temporary file for FreeRDP only. Certificate rejection stays enabled. The OS trust store is unchanged.

## Optional fixed profile

If your deployment cannot use discovery, you can still install with a trusted Explorer `.rdp` or an existing private `.pyz`. This skips the lookup and feed sign-in. Pass the file explicitly after the installer options.

```sh
curl -fsSL https://raw.githubusercontent.com/nalyDzzz/magaya-omarchy/main/install.sh | sh -s -- --attachments "$HOME/Downloads/Explorer.rdp"
```

The installer validates the routing fields but does not verify the RDP signature. Keep these files private and only import profiles from a trusted source. On Windows the official client normally saves `cpub-ExpExpl-*.rdp` under `%APPDATA%\Magaya Cloud`. You can optionally build the private launcher in PowerShell from the full source folder, transfer it privately to Omarchy and pass its path in place of the RDP file.

```powershell
$profiles = @(Get-ChildItem "$env:APPDATA\Magaya Cloud" -Filter 'cpub-ExpExpl-*.rdp')
if ($profiles.Count -ne 1) { throw 'Select the intended Explorer profile manually.' }
python magaya.py --build $profiles[0].FullName
python -I Magaya-Omarchy.pyz --check
```

## Contributing

After changing a file downloaded by the installer, run `python3 update_checksums.py` and commit the updated `install.sh` with your changes.

Run the offline tests with `python -B -m unittest -v` from the source folder. They use synthetic profiles and a simulated FreeRDP process.

When reporting an issue, include your Omarchy and FreeRDP versions, the steps to reproduce and the expected behavior. Use synthetic examples. Keep credentials, connection profiles, generated archives, routing values, customer documents, raw logs and unredacted screenshots out of public issues and commits.

## References

The [Arch package listing](https://archlinux.org/packages/extra/x86_64/freerdp/files/) identifies the client binary. The [FreeRDP manual](https://man.archlinux.org/man/extra/freerdp/xfreerdp3.1.en) covers RemoteApp, gateway, authentication and redirection options. [Magaya's migration FAQ](https://7221586.fs1.hubspotusercontent-na1.net/hubfs/7221586/Magaya%20Cloud%20Migration%20FAQ.pdf#page=2) describes browser access and integration limits. Check with Magaya for current support on your account.

## License

The launcher and its source code are available under the [MIT License](LICENSE). The two public GoDaddy intermediate certificates are third-party materials. Magaya is a separate commercial service. This project is independent of Magaya and is not endorsed by it.

# Magaya Explorer on Omarchy

Run Magaya Cloud Explorer in its own windows on Omarchy. FreeRDP connects to the Windows app hosted by Magaya. The launcher adds a desktop sign-in window, optional keyring login, clipboard sharing and local attachment handling on Hyprland through XWayland.

This is an **unofficial community project**. You need an authorized Magaya Cloud account, an internet connection and your own Explorer connection profile. No Magaya software, subscription or connection profile is included.

## Quick start

### 1. Get your Explorer profile

Open Explorer once through the official Magaya Cloud app on Windows. Press **Win+R**, enter `%APPDATA%\Magaya Cloud` and look for `cpub-ExpExpl-*.rdp`. If there are multiple files, confirm the right one with your administrator. If you have no Windows access, ask your administrator for a trusted Explorer profile for your deployment.

Transfer the file privately to Omarchy as `~/Downloads/Explorer.rdp`. The launcher validates selected fields but does not verify the RDP signature. Only use a profile from a trusted source. You can also [build on Windows](#build-or-refresh-the-route-on-windows) and transfer just the resulting archive.

### 2. Install on Omarchy

Run these commands in a terminal in your Omarchy desktop session. If you downloaded the [release source ZIP](https://github.com/nalyDzzz/magaya-omarchy/releases/latest), extract it and open a terminal in the extracted folder instead of running the `git clone` and `cd` commands.

```bash
sudo pacman -S --needed git python freerdp xorg-xwayland python-gobject gtk4 libadwaita libsecret gnome-keyring papers wl-clipboard gcc libx11
git clone https://github.com/nalyDzzz/magaya-omarchy.git
cd magaya-omarchy
chmod 600 "$HOME/Downloads/Explorer.rdp"
python3 -I magaya.py --build "$HOME/Downloads/Explorer.rdp" &&
    python3 -I Magaya-Omarchy.pyz --check &&
    python3 -I Magaya-Omarchy.pyz --install
```

**Keep the RDP file and the generated `Magaya-Omarchy.pyz` private.** The build copies three routing values into the launcher. It leaves out the original profile, username and credentials. If you built on Windows, install the dependencies above, run `chmod 600 Magaya-Omarchy.pyz` in the archive's directory and run the last two Python commands there.

The check runs offline. The installer builds the small X11 drop helper locally with gcc and libX11. Look for `xfreerdp3 found`, `Desktop libraries found` and `X11 display set`. Installation does not start a connection. Save work in any existing Magaya session before reconnecting.

### 3. Choose your integrations and sign in

For **View**, **Add…**, drag and drop, and file paste, [install the attachment add-in](#open-pdfs-excel-workbooks-and-word-documents) before connecting. You can also install it later and reconnect.

Open **Magaya Explorer** in the Omarchy application menu. Enter your full **Magaya Cloud** username (commonly `NETWORKID.username@magayacloud.com`) and cloud password. The launcher sends credentials to FreeRDP through a private pipe. No terminal is required. If prompted to download the Windows client update, press Escape.

**Remember password** also remembers the username. It saves the password in the desktop keyring for this account and connection profile. When the keyring is unlocked, anyone using your Linux session can open Magaya as you. On another machine or after a route change, enter the password again.

To change the saved password, open **Magaya Settings**, enter the new password and click **Save settings**. To forget it, uncheck **Remember password** and save. Leave the password field blank and the checkbox checked to keep the current password when changing sharing options.

**Share clipboard** starts on and remembers your last choice. With it enabled, Omarchy and the remote Magaya session can read each other's clipboard. General RDP file clipboard transfer stays disabled. The graphical launcher handles attachment paste separately. Turn sharing off before signing in if you handle sensitive clipboard content. The settings apply to the next connection. VirtualBox host clipboard settings are independent.

## Open PDFs, Excel workbooks and Word documents

Build the optional FreeRDP add-in from the same launcher archive you created above. Run these commands once from the directory containing the archive, then reconnect from **Magaya Explorer**. Only the final install command for the compiled library needs elevation after installing the build tools.

```bash
sudo pacman -S --needed gcc pkgconf
(
    set -e
    build=$(mktemp -d)
    python3 -I -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract("mgview.c", sys.argv[2])' Magaya-Omarchy.pyz "$build"
    cd "$build"
    cc -shared -pthread -fPIC -O2 -Wall -Wextra mgview.c $(pkg-config --cflags --libs freerdp3 winpr3) -o libmgview-client.so
    sudo install -Dm755 libmgview-client.so /usr/lib/freerdp3/libmgview-client.so
    rm -- mgview.c libmgview-client.so
    cd /
    rmdir "$build"
)
```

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

Use the graphical launcher with **View and add attachments** enabled. When upgrading from v0.3, rerun `--install` and reconnect. When upgrading from v0.2, install the new launcher and rebuild the add-in above. The earlier add-in supports viewing and export only. You can leave **Attachment folder** off.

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

The terminal version is still available for troubleshooting with `python3 -I Magaya-Omarchy.pyz`. For the tested account, leave `GatewayDomain` blank by pressing Enter and enter the cloud password at `GatewayPassword`. The username and routing values may appear in the local process list in this mode. Keep the terminal running until you close the session.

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
- `~/.config/magaya-explorer/preferences.json` (optional username and switches only)
- `/usr/lib/freerdp3/libmgview-client.so` (optional system add-in, remove with sudo after closing the session)

## Tested setup

On Omarchy 4.6.3 with FreeRDP 3.33.1 in VirtualBox, we tested keyring login, text paste, PDF and XLSX viewing, PDF export, drag and drop, file paste and the native **Add…** picker. Upload tests used an unsaved draft. Writer opened a sample DOCX through the local receiver. Live Word attachments, printing and email still need testing.

## Test before moving your workflow

1. Open a known record without changing it. Check dialogs, keyboard shortcuts, focus, scaling and reconnecting after sleep. Test each monitor you use.
2. For the graphical launcher, try copying harmless text both ways with **Share clipboard** enabled. In terminal mode all three integrations start off. Enable them individually by appending a flag to the terminal command.

   | Flag | What to test |
   | --- | --- |
   | `--clipboard` | Copy harmless text both ways. File clipboard transfer is disabled. |
   | `--exchange` | Import and export a disposable PDF through the writable `Exchange` drive, typically `\\tsclient\Exchange`. Only place files intended for the session in `~/Magaya-Exchange`. |
   | `--printers` | Request local printer redirection. Check print preview, then a test page or label for dimensions, margins and barcode quality. |

3. Verify the actual email workflow. The Windows installation includes a MAPI helper. This launcher has no local Outlook bridge. If Magaya needs that integration, test an approved alternative such as exporting a PDF and attaching it in your mail client.

## How it works

The Windows Electron client discovers your deployment, authenticates to an RD Web feed, selects the published app and downloads or refreshes a signed RDP file. It prepares Windows credentials and starts Microsoft Remote Desktop. The installed profile enables RemoteApp for `||ExpExpl` and requests all local drives, clipboard and printers.

The prototype uses a snapshot of the destination, gateway and load-balancing string. It requests the same Explorer alias through the gateway with network-level authentication and certificate checks. It forces gateway use instead of Windows gateway auto-detection. It does not implement the vendor's discovery, account management or feed refresh. It does not verify the original RDP file signature. Build only from a trusted profile generated by the official client.

The local drop helper uses [Hyprland’s Xdnd proxy support](https://github.com/hyprwm/Hyprland/blob/v0.57.2/src/xwayland/Dnd.cpp). It registers an unmapped proxy on the active FreeRDP window for the lifetime of the Attachments tab. It requests the URI list on drag entry because waiting until release can return a stale clipboard path on Hyprland 0.57.2. Late responses are ignored. Confirm the displayed path before sending.

The optional add-in uses the [FreeRDP dynamic virtual channel API](https://github.com/FreeRDP/FreeRDP/blob/3.33.1/include/freerdp/dvc.h) to receive a subset of the Windows client's attachment messages. A private Unix socket connects the add-in to the launcher. The live test used file data streamed through RDP. The additional HTTPS Azure Blob download handler has only been tested with simulated responses. No vendor DLL is distributed. The channel protocol is unofficial and may change.

## Certificate verification

The gateway supplied the GoDaddy DV R1v1 certificate but the guest needed the R1-to-G2 cross-certificate to complete the chain. The launcher includes the two intermediate certificates from [GoDaddy's repository](https://certs.godaddy.com/repository/) and checks their published DER fingerprints. It combines them with the guest's current CA bundle in a temporary file for FreeRDP only. Certificate rejection stays enabled. The OS trust store is unchanged.

## Build or refresh the route on Windows

Keep both supplied `.crt` files, `desktop.py`, `attachments.py`, `mgview.c`, `mgdrop.c` and `magaya-explorer.svg` alongside `magaya.py`. After a successful launch in the official app, run the following from the source folder in PowerShell. It replaces the local package. Transfer the new file and run `--install` again to update the menu copy. Rebuild the add-in if its source changes.

```powershell
$profiles = @(Get-ChildItem "$env:APPDATA\Magaya Cloud" -Filter 'cpub-ExpExpl-*.rdp')
if ($profiles.Count -ne 1) { throw 'Select the intended Explorer profile manually.' }
python magaya.py --build $profiles[0].FullName
python -I Magaya-Omarchy.pyz --check
```

## Contributing

Run the offline tests with `python -B -m unittest -v` from the source folder. They use synthetic profiles and a simulated FreeRDP process.

When reporting an issue, include your Omarchy and FreeRDP versions, the steps to reproduce and the expected behavior. Use synthetic examples. Keep credentials, connection profiles, generated archives, routing values, customer documents, raw logs and unredacted screenshots out of public issues and commits.

## References

The [Arch package listing](https://archlinux.org/packages/extra/x86_64/freerdp/files/) identifies the client binary. The [FreeRDP manual](https://man.archlinux.org/man/extra/freerdp/xfreerdp3.1.en) covers RemoteApp, gateway, authentication and redirection options. [Magaya's migration FAQ](https://7221586.fs1.hubspotusercontent-na1.net/hubfs/7221586/Magaya%20Cloud%20Migration%20FAQ.pdf#page=2) describes browser access and integration limits. Check with Magaya for current support on your account.

## License

The launcher and its source code are available under the [MIT License](LICENSE). The two public GoDaddy intermediate certificates are third-party materials. Magaya is a separate commercial service. This project is independent of Magaya and is not endorsed by it.

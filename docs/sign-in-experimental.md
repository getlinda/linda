## Speech before sign-in

Linda provides experimental sign-in accessibility for:

* LightDM, including Slick Greeter and GTK Greeter.
* GDM.
* SDDM.
* Plasma Login Manager.

GDM, SDDM and Plasma Login Manager require systemd user sessions.
The greeter needs working audio and AT-SPI accessibility. Wayland
greeters also require a version of linda-keyd that supports greeter
sessions. Desktop screen lockers are separate.

## Installation and prerequisites

Install the same version of Linda for the whole system and for your
desktop. Avoid keeping conflicting system installations.

The greeter looks for Linda in `/usr/local/bin`, `/usr/bin`,
`/run/current-system/sw/bin` and `/opt/linda/bin`, in that order.
A private Nix profile alone is insufficient.

Linda, its Python interpreter and its dependencies must be installed
in administrator-controlled locations.

Keep another working way to sign in while testing. Do not remove
your existing fallback screen reader.

## Coexistence with native GNOME login support

On systems offering the native GNOME login screen setting, choose
either that integration or experimental sign-in accessibility.
The experimental integration supports copied settings and approved
add-ons.

Disable the currently enabled integration and apply that change
before enabling the other. Save your work and restart before
testing the new configuration.

Existing administrator-created overrides of the GDM service may
require manual review. Linda does not automatically remove them
when enabling native GNOME login support.

## Enable Linda during sign-in

1. Choose your preferred synthesizer and save your configuration
   with Linda+Control+C.
2. Open Linda's General settings.
3. Check **Use Linda during sign-in**.
4. Choose **Copy saved settings for sign-in**.
5. Select speech, voice and audio, and any other settings you want
   to make available during sign-in.
6. Choose **Continue**.
7. If the add-on selection dialog appears, select the add-ons you
   want available during sign-in and choose **Continue**.
8. Review any security warning and approve the administrator prompt.
9. After the success message, press **OK**, then **OK** in General
   settings. Approve the separate startup change if prompted.
10. Save your work and restart the computer to test the login screen.

LightDM retains its startup configuration until the display manager
restarts. Signing out alone is insufficient after enabling Linda.

## Selective add-on copying

Linda can copy selected installed add-ons to the system-wide
sign-in configuration. This includes compatible speech synthesizer
add-ons.

The selection dialog uses individual checkboxes and provides
information about the available add-ons and their versions.

Previously copied add-ons that remain available are selected by
default. Clear the checkbox for any add-on you no longer want
available during sign-in.

To copy settings without add-ons, leave all add-on checkboxes
unchecked. This also removes previously copied add-ons from the
replacement snapshot.

Compatibility overrides for selected add-ons are copied when
available. This does not guarantee that an incompatible add-on
will work correctly.

Copy your saved settings again after changing your voice or
updating an add-on. Desktop add-on updates do not automatically
update the sign-in copy.

If an add-on fails at sign-in, use a working fallback reader,
select a bundled synthesizer in your desktop session, and copy
your settings again without the problematic add-on.

## Security and privacy

The copied configuration replaces the previous snapshot in
`/etc/linda/systemConfig`. Other local users can read it.

Leave personal dictionaries and profiles unchecked unless you
want to share them. Remote Access settings are excluded.

Only copy add-ons you trust. Add-ons running during sign-in can
access sensitive information, including passwords, and execute
code with the permissions of the greeter account.

Administrator authorization is required to publish the snapshot.
Selected add-ons are copied without preserving elevated file
privileges. Links and special files are rejected.

Linda checks that the system configuration tree is administrator-owned
and protected against modification by ordinary users before allowing
copied add-ons to load in a secure greeter session.

This protection is not an add-on sandbox. Administrator-approved
add-ons still execute code in the greeter account.

## Refresh after upgrading

Older generated sign-in configurations may explicitly disable
add-ons even after Linda has been upgraded.

In General settings, choose **Refresh sign-in configuration**
when the button is available. Review the warning and approve
the administrator prompt.

Refreshing updates recognized older generated configurations.
It does not enable a disabled greeter, copy additional add-ons,
or change the saved settings snapshot.

Customized administrator configurations are not automatically
migrated. Administrators should review their launch commands
and security requirements before changing them.

SDDM does not require this particular launcher migration.

Save your work and restart the computer after refreshing.

## Disable Linda during sign-in

Clear **Use Linda during sign-in** in General settings and press
**OK**. Approve the administrator prompt.

This leaves the saved system-wide snapshot on disk.

To remove copied add-ons, copy saved settings again with all
add-on checkboxes unchecked.

## Testing status

Native Plasma Login Manager startup and copied ReloqC speech
have been tested on Fedora Rawhide with Plasma Wayland and
SELinux enforcing.

The initial Plasma Login Manager setup wizard required Orca
during this test. Linda started automatically at the actual
login screen.

The selective add-on implementation has automated regression
coverage. Successful testing on Plasma Login Manager does not
establish that every add-on works on every supported greeter.

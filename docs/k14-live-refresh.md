# Live display and near-real-time synchronization

The website checks the configured local, read-only SQLite source every second by default. SQLite change detection includes WAL commits; a full reconciliation runs after changes and periodically (30 seconds by default). Attendance and Employee Profiles check for data revisions every second while visible, refresh changed views without a page reload, and preserve open editors and table scroll. Visible biometric diagnostics also check status every second.

| Stage | Default interval |
| --- | --- |
| Local Time.Net or connector SQLite → website | 1 second |
| Visible attendance/directory refresh | 1 second |
| Optional direct K14 name/ID discovery | 1 second, on a separate bounded, non-overlapping reader |
| Project connector poller (connector mode only) | 5 seconds |

The loops wait after processing; actual latency includes processing and upstream delivery. This is near-real-time polling, not a device push subscription. When using Time.Net alone, the website cannot import a punch before Time.Net receives it. Its own collection schedule controls confirmed work-code arrival. Do not launch a competing standalone attendance poller in Time.Net mode.

## Update existing installation

Stop the existing website process, pull the branch, and edit only the existing private configuration. Preserve the configured attendance source, database paths, secrets, and roster authorization settings.

```dotenv
K14_SYNC_INTERVAL_SECONDS=1
K14_ROSTER_INTERVAL_SECONDS=1
K14_POLLER_INTERVAL_SECONDS=5
```

The attendance timer remains opt-in (`K14_ATTENDANCE_SYNC_ENABLED=true` on the approved host). An old explicit interval overrides the default until edited. Restart the original website (one worker), and hard-refresh the browser. If using the project's connector poller, restart that existing poller with the updated settings; if using an external poller, its own interval must be set separately. Do not run two pollers. Direct roster discovery remains opt-in and reads only ID/name metadata. Newly discovered employees still require HR authorization for their biometric attendance to import; existing employees retain their source and authorization. On profile completion or a corrected legal name, the protected manual DTR snapshot reconciles the uniquely matched employee immediately. The existing worker also requests a configured, authorized Google Sheet refresh without blocking the profile save. Manual rows remain fallback evidence; biometric and HR-approved slots retain priority.

## Verify on the office host

1. Keep the Attendance page open. Make an ordinary authorized test punch and note its time.
2. Check when the punch reaches the configured source and website; verify that the correct work code is preserved.
3. Confirm the open DTR updates without a reload and no duplicate appears.
4. For an approved new enrolment, verify the name/ID appears in Employee Profiles, then complete the existing HR registration and sync authorization. Confirm its punches appear after authorization.
5. If the source itself takes minutes to receive a punch, investigate the device/Time.Net connection and collection schedule. If the terminal becomes slow during direct reads, increase its poll/roster interval.

No device settings, official attendance, or fingerprint templates are modified by this update.


## Device user removal

With direct K14 roster discovery enabled, a complete, count-verified device
roster is also reconciled against device-linked employee profiles. A missing ID
is automatically archived (not erased), its biometric import authorization is
revoked, and the active directory and attendance register update on their
normal refresh cycles. Previously stored punches, manual DTR, filings and
payroll remain intact; prior-month registers retain historical employees.
A failed/incomplete roster read never archives anyone. Empty or unusually large
removals require another matching complete read. Excluded IDs and manual-only
unconfirmed employees are not automatically archived. An ID returning to the
device does not reactivate a profile: HR must confirm the same employee,
restore the profile and explicitly authorize attendance again. Never reuse IDs.

## Optional direct near-real-time attendance in Time.Net mode

Set the following private configuration and restart the website on the approved
host (do not run the separate legacy K14 collector):

```dotenv
NCSC_ATTENDANCE_SOURCE=bionet
K14_ROSTER_SOURCE=device
K14_ROSTER_DISCOVERY_ENABLED=true
K14_ATTENDANCE_SYNC_ENABLED=true
K14_SYNC_INTERVAL_SECONDS=1
K14_ROSTER_INTERVAL_SECONDS=1
K14_DIRECT_ATTENDANCE_ENABLED=true
```

The same read-only direct K14 session retrieves roster metadata and, when the
device transaction count changes, recent raw scans. It also rechecks on a
60-second schedule and on authorization changes. It never downloads the full
logs every second unnecessarily or creates a separate competing website device
reader. No enrollment, fingerprints, device settings or vendor database are
modified. Failed log downloads do not prevent valid roster discovery; retry
downloads after a short pause. Only approved current device IDs and records
from the running service's current observation window are imported directly.
History remains the vendor source's responsibility. Direct results lack verified
work codes and remain pending until exact vendor/USB evidence confirms them.
If the device or Time.Net cannot handle concurrent collection, disable this
option and adjust Time.Net's System > Config > Calculation Task schedule.
One second is a target polling interval, not a guarantee of network, device
or vendor confirmation latency. Test the physical K14 before operational use.

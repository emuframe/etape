"""The management API, described: an OpenAPI 3.1 document made in memory.

GET /api/v1/openapi.json answers it, and docs/etape-openapi.json is the same
one (tools/gen_version.py writes it).  It is made of the ROUTES of
per_drive_api, which say what is served and the permission of each, and of the
tables here, which say the rest: OPERATIONS, a row for each route; SCHEMAS, a
line for each shape; TEXTS, what a shape or a key is.

A line of SCHEMAS is a list of name:type:
  name?           it may be absent: its text says when it is there
  str int num bool any null, or the name of another shape
  A|B             either; |null, or nothing
  [X]  {X}        a list of X; a map of names to X
  (a,b)           a text, one of these today (x-extensible-enum): a client
                  has to take another one too
  <a,b>  true     a text of a request, only one of these; only true
  +Base           also what Base has
A line that is only A|B is one of those shapes.

Every object is open: a later version may answer keys that this document does
not have, and a client ignores them.  The tests do not: each answer that they
see has to be the one described here (tests/answers_check.py).
"""
from collections import namedtuple
import functools

from per_drive_export import FORMATS

OPEN = 'none'                   # x-etape-permission of what is asked without a credential
SELF = 'self'                   # and of what any user may ask about itself
UNLISTED = ('GET /health', 'GET /ready', 'GET /auth', 'POST /login')      # those are not in ROUTES

SCHEMAS = {
    # errors
    'Error': 'error:str',
    'LockedError': '+Error lock:(user,address)',
    'Refused': '+Error change_password?:(given,expired)',
    'ReleaseRefused': '+Error overwritten?:OpenRange files?:[TapeFile] files_total?:int '
                      'warnings?:[str]',
    'RestoreRefused': '+Error newer_image?:str',
    # the server
    'Health': 'status:str',
    'Ready': 'status:str libraries:int libraries_missing:int ha?:(HELD)',
    'NotReady': 'status:str reasons:[str]',
    'AuthMode': 'mode:(token,users)',
    'Status': 'product:str protocol:int instance:str|null store_id:str|null pid:int started:str '
              'server_time:str pending_restart:bool restart_commands:[str] listener:Listener|null '
              'zos_connected:bool systems?:{SystemNow} libraries:int libraries_missing:[str] '
              'units:int session_limit:int sessions:int mounted:int retained:int '
              'scratch_supply:SupplySummary disk?:DiskSummary cloud:CloudSummary|null '
              'alerts:AlertsSummary|null certificates:[Certificate] drain:DrainSummary|null '
              'ha?:HaSummary',
    'DrainSummary': 'action:(restart,stop) state:(RUNNING,ENDING) by:str|null ends:str '
                    'mounted:int|null',
    'Listener': 'host:str port:int loopback_only:bool',
    'SystemNow': 'zos_connected:bool sessions:int addresses:[str]',
    'SupplySummary': 'state:(ok,low,empty)|null libraries:{(ok,low,empty)}',
    'DiskSummary': 'state:(ok,unknown,warning,critical) checked:str|null interval_seconds:num '
                   'libraries:{Disk}',
    'CloudSummary': 'state:(off,ok,behind,failing) paused:bool libraries:{(off,ok,behind,failing)}',
    'AlertsSummary': 'age:num|null interval_seconds:num active:int critical:int warning:int '
                     'worst:(critical,warning)|null destinations:int failing:int',
    'Certificate': 'use:str ends:str|null days_left:int|null state:(ok,ending,ended,unknown) '
                   'since:str|null problem:(unread,not_pem,mismatch,encrypted,ended,not_yet,'
                   'untrusted,failed)|null',
    'HaSummary': 'node:str epoch:int state:(STARTING,HELD,DRAINING,RELEASED)|null',
    'Setup': 'zos_folder:str|null files:{str} present:[str]',
    # the planned restart or stop of a server
    'ServerDrain': 'started:str supervisor:str|null restart:RestartEstimate jobs:bool '
                   'drain:PlannedEnd|null',
    'RestartEstimate': 'seconds:num limit_seconds:num fits:bool start_seconds:num '
                       'delay_seconds:num|null volumes_added:int refused:str|null',
    'PlannedEnd': 'id:str action:(restart,stop) state:(RUNNING,ENDING,EXPIRED,CANCELLED,FAILED,'
                  'STOPPED) by:str|null started:str ends:str deadline_seconds:num hold_seconds:num '
                  'left_seconds:num tries:int mounted:int|null waiting_for:[MountedFor] '
                  'orders:[str] recalls:[RecalledFor] mounts_waiting:int answer:str anyway:bool '
                  'note:str|null',
    'RecalledFor': 'volume:str library:str bytes:int size:int',
    'MountedFor': 'volume:str library:str system:str|null unit:str job:str|null jobid:str|null '
                  'user:str|null since:str',
    'ServerDrainOrder': 'action:<restart,stop> deadline_seconds?:num hold_seconds?:num '
                        'started?:str anyway?:bool',
    # libraries and units
    'Libraries': 'libraries:[Library]',
    'Library': '+LibraryBase units:str',
    'LibraryDetail': '+LibraryBase units:[Unit] media:{int}',
    'LibraryBase': 'name:str primary:bool standalone:bool state:(open,missing,opening) '
                   'missing:Missing|null library_id:str|null drive_type:(3480,3490E,3590) '
                   'systems?:[str] tape_directory:str storage:Storage|null disk?:Disk|null '
                   'image_scrub:ImageScrub|null '
                   'unit_count:int sessions:int mount_slots:int mounted:int volumes:int '
                   'eccst_volumes:int ehpct_volumes:int scratch:{int} scratch_media:{Medium}|null '
                   'scratch_state:(ok,low,empty)|null quarantine_days:num|null capacity_bytes:int '
                   'capacity:{int} capacity_ibm:{int} capacity_mode:(device,channel) '
                   'max_block:int require_vol1:bool cloud:LibraryCloud|null mount_hash?:{int} '
                   'fsyn?:{int}',
    'Missing': 'reason:(unreached,not_mounted,empty,held,failed) text:str since:str',
    'Storage': 'kind:(local,network) fstype:str source:str',
    'Disk': 'state:(ok,unknown,warning,critical) used_percent:num|null free_bytes:int|null '
            'total_bytes:int|null checked:str|null warn_percent:num critical_percent:num '
            'refuse_scratch_percent:num|null refusing_scratch:bool error?:str',
    'ImageScrub': 'days:num mb_per_second:num checked:int|null never_checked:int|null '
                  'oldest:str|null mismatches:int|null last_mismatch:LastMismatch|null '
                  'reading:str|null first_round:bool|null late:bool|null',
    'LastMismatch': 'volume:str at:str',
    'Medium': 'cartridge:(CST,ECCST,HPCT,EHPCT) volumes:int scratch:int|null threshold:int|null '
              'threshold_default:bool|null state:(ok,low,empty)|null',
    'LibraryCloud': 'copy:bool copy_after_minutes:num behind_hours:num evict:Evict|null',
    'Evict': 'start_percent:num stop_percent:num min_age_hours:num',
    'Unit': 'device:str system?:str session:bool volume:str|null',
    'Devices': 'devices:[Device]',
    'Device': '+Unit library:str drive_type:(3480,3490E,3590)',
    'Systems': 'count:int systems:[System] etp2_tls:Etp2Tls|null',
    'System': 'name:str sysplex:str|null addresses:[str] zos_connected:bool units:int '
              'sessions:int mounted:int libraries:[str] shared:[str] last_helo:str|null '
              'last_helo_device:str|null peer:str|null tls:(off,optional,required) '
              'tls_names:[str] sessions_tls:int sessions_plain:int '
              'certificate:ZosCertificate|null tls_refused:TlsRefused|null',
    'Etp2Tls': 'certificate:ZosCertificate client_cas:[ClientCa] handshakes:int '
               'handshakes_failed:int not_taken:str|null',
    'ZosCertificate': 'subject:str names:[str] sha256:str not_after:str days_left:int',
    'ClientCa': 'subject:str not_after:str days_left:int',
    'TlsRefused': 'time:str reason:str peer:str',
    'Config': 'pending_restart:bool age:int libraries:[SavedLibrary]',
    'SavedLibrary': 'name:str primary:bool running:bool pending:[str] standalone:bool '
                    'library_id:str|null drive_type:(3480,3490E,3590) systems?:[str] '
                    'tape_directory:str storage:(local,network)|null units:str unit_count:int '
                    'volumes:int capacity_bytes:int capacity:{int} capacity_ibm:{int} '
                    'capacity_mode:(device,channel) max_block:int require_vol1:bool '
                    'scratch_threshold:{int}|null cloud:LibraryCloud|null',
    'NewLibrary': 'name:str tape_directory:str devices:str|[str] library_id?:str '
                  'drive_type?:<3480,3490E,3590> standalone?:bool systems?:[str] '
                  'storage?:<local,network> capacity?:{int} capacity_bytes?:int '
                  'capacity_mode?:<device,channel> max_block?:int require_vol1?:bool '
                  'scratch_threshold?:{int}',
    'LibraryPatch': 'library_id?:str|null drive_type?:<3480,3490E,3590> devices?:str|[str] '
                    'systems?:[str] storage?:<local,network>|null capacity?:{int}|null '
                    'capacity_bytes?:int|null capacity_mode?:<device,channel> max_block?:int '
                    'require_vol1?:bool scratch_threshold?:{int}|null',
    'LibraryChanged': 'library:str restart_required:bool',
    'LibraryCreated': '+LibraryChanged tape_directory:str',
    'LibraryDeleted': '+LibraryChanged deleted:bool',
    # volumes
    'Volumes': 'library:str standalone:bool counts:{int} ledgers_age:int|null places_age:int|null '
               'total:int offset:int limit:int|null volumes:[Volume]',
    'Volume': 'volume:str state:(SCRATCH,PRIVATE,UNKNOWN,MOUNTED,RETAINED,RESERVED) '
              'status:(SCRATCH,PRIVATE,UNKNOWN) media:(CST,ECCST,HPCT,EHPCT) since?:str|null '
              'source?:str|null device:str|null mode?:(R,W) system?:str|null retained:bool '
              'reason?:str|null dirty?:str|null ledger?:Ledger|null '
              'place:(disk,both,cloud,missing)|null copied_at:str|null',
    'NewVolumes': 'VolumeRange|VolumeCount|VolumeList',
    'VolumeRange': 'first:str last:str media?:<CST,ECCST,HPCT,EHPCT>',
    'VolumeCount': 'first:str count:int media?:<CST,ECCST,HPCT,EHPCT>',
    'VolumeList': 'volumes:[str] media?:<CST,ECCST,HPCT,EHPCT>',
    'VolumesAdded': 'VolumesConfigured|VolumesRegistered',
    'VolumesConfigured': '+LibraryChanged volumes:int media:(CST,ECCST,HPCT,EHPCT) created:int '
                         'existing:int',
    'VolumesRegistered': '+LibraryChanged volumes:int media:(CST,ECCST,HPCT,EHPCT) created:int '
                         'first:str last:str scratch:int',
    'ScratchOrder': 'since?:str|null',
    'VolumeFresh': '+LibraryChanged volume:str status:(SCRATCH) quarantine:str',
    'Verified': 'volume:str result:(ok,mismatch,skipped) bytes:int detail:str',
    'CloudOrdered': 'library:str volume:str order:(copy,recall,evict) '
                    'place:(disk,both,cloud,missing)|null position:int|null',
    # what an operator asks every day (design 190)
    'Units': 'server_time:str jobs:bool count:int units:[UnitNow]',
    'UnitNow': 'device:str system:str|null library:str drive_type:(3480,3490E,3590) session:bool '
               'volume:str|null working:Working|null use:Use|null last_use:Use|null '
               'waiting:Waiting|null refused:RefusedMount|null',
    'Working': 'order:str seconds:num',
    'Use': 'volume:str library:str|null mode:(R,W)|null since:str|null ended:str|null '
           'how:(unloaded,lost)|null seconds:int|null job_from:(mount,open,before)|null opens:int '
           'file_open:bool moving:(read,write)|null moved_at:str|null bytes_written:int '
           'bytes_read:int blocks_written:int blocks_read:int job:str|null jobid:str|null '
           'user:str|null step:str|null procstep:str|null dsn:str|null file:int|null '
           'open:str|null opened:str|null',
    'Asked': 'volume:str library:str|null text:str job:str|null jobid:str|null user:str|null',
    'Waiting': '+Asked why:(recall,image,library) since:str',
    'RefusedMount': '+Asked status:int at:str',
    'Found': 'prefix:str total:int offset:int limit:int volumes:[FoundVolume] '
             'libraries_missing:[str]',
    'FoundVolume': 'volume:str library:str status:(SCRATCH,PRIVATE,UNKNOWN)|null '
                   'state:(SCRATCH,PRIVATE,UNKNOWN,MOUNTED,RETAINED,RESERVED)|null '
                   'media:(CST,ECCST,HPCT,EHPCT) device:str|null system:str|null mode:(R,W)|null '
                   'since:str|null source:str|null retained:bool|null reason:str|null '
                   'place:(disk,both,cloud,missing)|null copied_at:str|null',
    'Cards': 'volume:str jobs:bool count:int cards:[Card]',
    'Card': '+FoundVolume drive_type:(3480,3490E,3590) standalone:bool '
            'reason_code:(WRITE_CUT,COMMIT_FAILED,LEDGER_DAMAGED,LEDGER_UNREADABLE,SESSION_ENDED,'
            'IMAGE_NOT_VERIFIED,OTHER)|null use:CardUse|null waiting:[CardWaiting] sizes:Sizes '
            'older:[OlderImage]|null copies:[CloudCopy]|null ledger:Ledger|null '
            'remedies:[(rollback,release,replace,order,cancel)]|null check:Checked|null '
            'files:CardFiles|null mounts:CardMounts|null '
            'unknown:{(library,folder,journal,busy,permission,off)}',
    'CardUse': '+Use system:str|null device:str',
    'CardWaiting': '+Waiting system:str|null device:str',
    'Sizes': 'capacity_bytes:int capacity_counts:(stored,used) stored_bytes:int|null '
             'used_bytes:int|null blocks:int|null tape_marks:int|null filled_percent:num|null '
             'used_at:str|null',
    'OlderImage': 'folder:str event:(replacement,scratch,rollback,release,restore,other) '
                  'at:str|null image:bool bytes:int|null',
    'CloudCopy': 'at:str bytes:int current:bool checked_at:str|null',
    'Checked': 'at:str|null result:(ok,mismatch) current:bool|null',
    'Looked': 'truncated:bool down_to:str|null away:[str]',
    'CardFiles': '+Looked known:(whole,part,doubtful) count:int rows:[CardFile]',
    'CardFile': 'file:int dsn:str|null job:str|null jobid:str|null user:str|null step:str|null '
                'created:str|null written:str blocks:int|null result:(NORMAL,ABEND)|null',
    'CardMounts': '+Looked rows:[CardMount]',
    'CardMount': 'device:str system:str|null library:str|null mode:(R,W)|null job:str|null '
                 'jobid:str|null user:str|null step:str|null dsn:str|null opens:int '
                 'mounted:str|null ended:str|null seconds:int|null bytes_written:int|null '
                 'bytes_read:int|null how:(unloaded,lost)|null resumed:bool|null opened:str|null',
    'Totals': 'library:str volumes:int by_state:[StateTotal] bytes:int|null images:int|null '
              'capacity_bytes:int biggest:[TopTape]|null idle:[TopTape]|null age:int|null '
              'growth:Growth|null unknown:{(folder,journal)}',
    'StateTotal': 'state:(SCRATCH,PRIVATE,UNKNOWN,MOUNTED,RETAINED,RESERVED) volumes:int '
                  'bytes:int|null images:int|null',
    'TopTape': 'volume:str state:(SCRATCH,PRIVATE,UNKNOWN,MOUNTED,RETAINED,RESERVED) bytes:int '
               'capacity_bytes:int used_at:str',
    'Growth': 'days:[GrowthDay] from:str|null truncated:bool away:[str] age:int|null',
    'GrowthDay': 'day:str mounts:int grown_bytes:int bytes_written:int bytes_read:int',
    'Usage': '+Looked by:[(job,jobid,user,system,library,device,volume,day)] since:str|null '
             'until:str|null count:int limit:int totals:UsageSum rows:[UsageRow] from:str|null '
             'scanned:int',
    'UsageSum': 'mounts:int volumes:int seconds:int bytes_written:int bytes_read:int '
                'grown_bytes:int first:str|null last:str|null',
    'UsageRow': '+UsageSum job?:str|null jobid?:str|null user?:str|null system?:str|null '
                'library?:str device?:str volume?:str day?:str',
    # retained volumes
    'Retained': 'count:int volumes:[RetainedVolume] libraries_missing:[str]',
    'RetainedVolume': 'volume:str library:str standalone:bool since:str|null '
                      'source:(startup,catalog) reason:str|null reason_code:(WRITE_CUT,'
                      'COMMIT_FAILED,LEDGER_DAMAGED,LEDGER_UNREADABLE,SESSION_ENDED,'
                      'IMAGE_NOT_VERIFIED,OTHER) device:str|null system?:str|null '
                      'ledger:Ledger|null remedies:[(rollback,release,replace,order,cancel)]',
    'Ledger': 'LedgerState|LedgerUnreadable',
    'LedgerState': 'state:(CLEAN,MOUNTED,DIRTY,RECOVERY,REJECTED) digest:str before:str|null '
                   'uncommitted:bool damage:Damage|null torn:bool action:(release,replace)|null '
                   'rollback:bool replacement?:Replacement|null',
    'LedgerUnreadable': 'state:(UNREADABLE) error:str',
    'Damage': 'line:int reason:str last:bool',
    'Replacement': 'agent:bool by:(flow,order)|null operator:str|null since:str|null '
                   'step:str|null basis:(rmm-replace,no-data)|null '
                   'waiting:(HOLD,OPEN,RETURNED,ROLLBACK)|null cancel:bool error:RmmError|null',
    'RmmError': 't:str text:str',
    'ReplaceOrder': 'digest:str cancel?:true',
    'ReplaceDone': 'VolumeFresh|ReplacementCancelled',
    'ReplacementOrdered': 'library:str volume:str ordered:bool already:bool operator:str since:str',
    'ReplacementCancelled': 'library:str volume:str cancelled:bool agent:bool marked:bool|null '
                            'commands:[str] notes:[RmmNote]',
    'RmmNote': 'code:str text:str',
    'RmmLeft': 'step:str|null commands:[str] notes:[RmmNote]',
    'ReleaseOrder': 'digest:str discard_uncommitted?:bool overwritten_returns?:int',
    'Released': 'library:str volume:str released:bool state:(CLEAN,MOUNTED,RECOVERY,REJECTED) '
                'changed:bool uncommitted_discarded:bool overwritten:OpenRange|null '
                'warnings:[str] rmm:RmmLeft quarantine:str|null image:Image',
    'Image': 'name:str records:int sha256:str size:int',
    'OpenRange': 'from:int to:int|null known:bool',
    'Range': 'from:int to:int known:bool',
    'TapeFile': 'number:int name:str|null blocks:int complete:bool end:str|null returns:bool',
    'RollbackBase': 'library:str volume:str state:(CLEAN,MOUNTED,DIRTY,RECOVERY,REJECTED) '
                    'labelled:bool files:[TapeFile] files_total:int committed:Committed lost:Lost '
                    'overwritten:Range|null warnings:[str] rmm:RmmLeft resumed:bool',
    'RollbackView': '+RollbackBase digest:str standalone:bool',
    'RolledBack': '+RollbackBase rolled_back:bool quarantine:str',
    'RollbackOrder': 'digest:str writer_ended:true overwritten_returns?:int',
    'Committed': 'records:int bytes:int',
    'Lost': 'blocks:int|null tapemarks:int|null bytes:int|null torn:bool file:LostFile '
            'more:[str|null]',
    'LostFile': 'number:int|null name:str|null',
    # quarantine
    'Quarantine': 'library:str quarantine_days:num|null age:int count:int bytes:int '
                  'last_purge:LastPurge|null total:int offset:int limit:int|null '
                  'folders:[QuarantineFolder]',
    'QuarantineFolder': 'folder:str volume:str event:(scratch,replacement,rollback,release,restore,'
                        'other) at:str|null files:int bytes:int image:bool dataset:str|null '
                        'delete_at:str|null stays:(OFF,ORDER,UNREAD,UNCOUNTED,OTHER)|null',
    'LastPurge': 'at:str days:num folders:int bytes:int failed:[NotPurged]',
    'NotPurged': 'folder:str reason:str',
    'RestoreView': 'library:str volume:str standalone:bool status:(SCRATCH,PRIVATE,UNKNOWN) '
                   'since:str|null source:str|null written:bool in_place:bool '
                   'image:ImageSum|null can:bool why:str|null pending:RestorePending|null '
                   'rmm_agent:bool '
                   'folders:[RestoreFolder]',
    'RestorePending': 'folder:str operator:str|null since:str',
    'RestoreFolder': 'folder:str event:(scratch,restore) at:str|null bytes:int delete_at:str|null '
                     'stays:(OFF,ORDER,UNREAD,UNCOUNTED,OTHER)|null can:bool why:str|null '
                     'where:(disk,cloud)|null image:ImageSum|null labelled:bool|null '
                     'files_total:int files:[RestoreFile] zos:ZosSteps|null',
    'RestoreFile': 'number:int sequence:int name:str|null dsn:str|null blocks:int complete:bool '
                   'more_volumes:bool',
    'ImageSum': 'sha256:str size:int records:int',
    'ZosSteps': 'before:[str] after:[str] by_hand:int',
    'RestoreOrder': 'folder:str newer_image?:str|null',
    'Restored': 'library:str volume:str restored:bool status:(PRIVATE) folder:str '
                'where:(disk,cloud) image:ImageSum quarantine:str resumed:bool standalone:bool '
                'rmm_agent:bool zos:ZosSteps|null',
    # the copies in the cloud
    'Cloud': 'configured:bool endpoint:str|null region:str|null bucket:str|null prefix:str|null '
             'storage_class:str|null state:(off,ok,behind,failing) paused:bool paused_by:str|null '
             'paused_at:str|null last_error:CloudError|null transfers:[Transfer] queue:[Queued] '
             'queue_total:QueueTotal libraries:{CloudLibrary}',
    'CloudError': 'code:str|null text:str|null since:str|null at:str|null',
    'Transfer': 'kind:(copy,recall) library:str volume:str bytes:int size:int started:str '
                'attempt:int',
    'Queued': 'kind:(copy,recall,evict) library:str volume:str position:int since:str '
              'attempts:int last_error:CloudError|null next:str|null',
    'QueueTotal': 'copy:int recall:int',
    'CloudLibrary': 'copy:bool copy_after_minutes:num|null behind_hours:num|null evict:Evict|null '
                    'state:(off,ok,behind,failing) oldest:Oldest|null last_error:CloudError|null '
                    'places:{int|null} places_age:int|null cloud_bytes:int|null '
                    'cloud_only_bytes:int|null check:BucketCheck|null',
    'Oldest': 'volume:str since:str',
    'BucketCheck': 'at:str missing:[str] archived:[str] unknown:int',
    'Paused': 'paused:bool',
    # the alerts
    'Alerts': 'server_time:str age:num|null interval_seconds:num heartbeat_minutes:num '
              'active:[Alert] '
              'recent:[EndedAlert] destinations:[Destination] deliveries:[Delivery] muted:[str]',
    'Alert': 'key:str alert:str severity:(critical,warning) library:str|null system:str|null '
             'destination:str|null since:str text:str details:{any}',
    'EndedAlert': '+Alert ended:str',
    'Destination': 'name:str type:(webhook,syslog) target:str confirms:bool '
                   'min_severity:(critical,warning) state:(idle,ok,failing) waiting:int '
                   'dropped:int last_sent:str|null last_error:SendError|null',
    'SendError': 'text:str since:str at:str attempts:int',
    'Delivery': 'n:int at:str destination:str change:(raised,changed,ended,repeat,test) '
                'alert:str|null key:str|null outcome:(sent,retrying,failed,dropped) '
                'confirmed:bool attempts:int error:str|null',
    'AlertTest': 'destination:str',
    'AlertTestQueued': 'destination:str n:int',
    # the journals
    'Audit': 'count:int scanned:int truncated:bool records:[AuditRecord] next:str|null away:[str]',
    'AuditRecord': 'n:int event:str received:str previous:str system?:str device?:str '
                   'volume?:str|null volume_raw?:str time?:str|null job?:str|null jobid?:str|null '
                   'user?:str|null step?:str|null procstep?:str|null dsn?:str|null file?:int|null '
                   'vseq?:int mgen?:int func?:str open?:str via?:str epoch?:str seq?:int '
                   'result?:(NORMAL,ABEND) blocks?:int|null code?:str|null rsn?:str|null '
                   'lost?:int note?:str|null owner?:str library?:str holder?:str '
                   'holder_device?:str cycles?:int cooldown_s?:num label?:str mode?:(R,W)|null '
                   'opens?:int mounted?:str ended?:str seconds?:int bytes_written?:int '
                   'bytes_read?:int blocks_written?:int blocks_read?:int image_bytes?:int|null '
                   'grown_bytes?:int|null how?:(unloaded,lost) resumed?:bool peer?:str reason?:str '
                   'tls?:str sha256?:str',
    'AdminLog': 'count:int scanned:int truncated:bool entries:[AdminEntry] next:str|null away:[str]',
    'AdminEntry': 'n:int time:str operator:str key?:KeyUsed|null client:str method:str path:str '
                  'request:any status:int result:any',
    'KeyUsed': 'id:str name:str|null',
    # users
    'Login': 'user:str password:str',
    'Me': 'user:str kind:(session,key,token) mode:(token,users) roles:[str] permissions:[str] '
          'change_password:(given,expired)|null min_password:int',
    'Session': '+Me session:str',
    'LoggedOut': 'logout:str',
    'PasswordChange': 'current:str new:str',
    'PasswordChanged': 'password:str login_again:bool',
    'Keys': 'count:int keys:[Key]',
    'Key': 'id:str name:str|null created:str last_used:str|null expires:str|null expired:bool',
    'NewKey': 'name:str days?:int|null password:str',
    'KeyCreated': '+Key key:str',
    'KeyRevoked': 'revoked:str',
    'Users': 'count:int users:[User]',
    'User': 'name:str active:bool roles:[str] locked:bool lock:(user,address)|null '
            'locked_addresses:int keys:int tool_keys:int change_password:(given,expired)|null '
            'created:str changed:str',
    'NewUser': 'name:str password:str roles:[str]',
    'UserCreated': 'user:str roles:[str]',
    'UserPatch': 'roles?:[str] active?:bool password?:str unlock?:bool revoke_keys?:bool',
    # the registered servers
    'Peers': 'count:int peers:[Peer]',
    'Peer': 'name:str url:str',
    'PeerRemoved': 'removed:str',
    # high availability
    'Ha': 'HaStarting|HaLease',
    'HaStarting': 'node:str epoch:int state:null',
    'HaLease': 'node:str node_id:str epoch:int state:(STARTING,HELD,DRAINING,RELEASED) '
               'counter:int permit_seconds:num renewal:HaRenewal echo:{str} from:HaOrigin|null '
               'door:str|null api:str|null times:str fence:str|null directory:str '
               'drain:HaDrainNow|null standbys:[str]',
    'HaRenewal': 'last_ms:num max_ms:num late:int failures:int reopens:int last_error:str|null',
    'HaOrigin': 'epoch:int node:str how:(first,released,restart,operator,automatic,tool) '
                'operator?:str powered_off?:bool fenced?:bool silence?:num',
    'HaDrain': 'id:str state:(RUNNING,RELEASING,EXPIRED,FAILED,STOPPED) origin:(api,node) '
               'epoch:int deadline:num hold:num stop:bool force:bool started:str ends:str '
               'tries:int mounted:int|null volumes:[str] answer:str to:str|null standbys?:[str] '
               'how?:(DRAINED,FORCED)',
    'HaDrainNow': '+HaDrain left:num admission:HaAdmission',
    'HaAdmission': 'closed:bool ended:str|null inside:int waiting:int held:int',
    'HaDrainOrder': 'deadline_seconds?:num hold_seconds?:num stop?:bool',
    'HaReleaseOrder': 'deadline_seconds?:num hold_seconds?:num force?:bool',
}

# 'Shape', or 'Shape.key key...'.  What a request may leave out says what is
# done without it.
TEXTS = {
    'Error': 'Why it was refused, or what failed.',
    'Error.error': 'English, for a person.',
    'LockedError.lock': 'user: for everyone, some minutes; address: from the address that asked.',
    'ReleaseRefused': 'Why the volume is not released.',
    'ReleaseRefused.overwritten files files_total warnings':
        'Only when files that the cut write was going over would come back: the order is accepted '
        'with "overwritten_returns", the "from" of "overwritten".',
    'Health.status': 'ok',
    'Ready.status': 'ready',
    'Ready.libraries_missing': 'How many of the libraries are not in service.',
    'Ready.ha': 'Only on a node of a high-availability pair.',
    'NotReady.status': 'not ready',
    'AuthMode.mode': 'token: the server has no user yet and takes its single token.',
    'Status.product': 'The version of the server.',
    'Status.protocol': 'The version of the protocol that it speaks with z/OS.',
    'Status.instance': 'The name of this server.',
    'Status.pending_restart': 'The saved configuration is not the one that it runs with.',
    'Status.restart_commands': 'How this server is restarted, as it was installed.',
    'Status.listener': 'Where z/OS connects; null: it does not listen yet.',
    'Status.zos_connected': 'The control session of z/OS (of any system) is up.',
    'Status.systems': 'By name; only on a server whose configuration names its z/OS systems.',
    'Status.libraries_missing': 'Those that are not in service.',
    'Status.session_limit': 'The sessions that it admits: one a unit, and one of control a system.',
    'Status.scratch_supply': 'The scratch volumes of the stand-alone libraries that are open.',
    'Status.disk': 'Only when the server looks at the space of its folders.',
    'Status.cloud': 'null: nothing of this server is in a cloud.',
    'Status.alerts': 'null: they could not be started.',
    'Status.certificates': 'Those that this server uses; []: none, or nobody looks at them.',
    'Status.ha': 'Only on a node of a high-availability pair.',
    'SupplySummary.state': 'The worst; null: there is no stand-alone library.',
    'DiskSummary.state': 'The worst of them.',
    'AlertsSummary.age': 'Seconds since the server last looked; null: not once yet.',
    'AlertsSummary.failing': 'How many of the destinations do not take the alerts.',
    'Certificate.use': 'api; etp2 and etp2-ca, those of the ETP2 port and of the authorities of '
                       'the z/OS systems; node and node-ca, on a node of a high-availability pair; '
                       'and the ca_file of others: cloud-ca, and alerts-ca/ with the name of a '
                       'destination.',
    'Certificate.ends': 'null: its file could not be read yet.',
    'Certificate.days_left': 'Whole days; negative after its end.',
    'Certificate.state': 'ending: in 30 days or less.',
    'Certificate.since': 'Since when this server has it.',
    'Certificate.problem': 'Why what its files have now is not in service; null: it is.',
    'HaSummary.state': 'null: it has no lease yet.',
    'Setup': 'The folder that the installer made for the z/OS side.',
    'Setup.files': 'By name, whole.',
    'Setup.present': 'The names of all the files that are in it.',
    'LibraryBase.primary': 'The first one: its folder has the state of the server too.',
    'LibraryBase.standalone': 'Its scratch volumes are kept here, not by DFSMSrmm.',
    'LibraryBase.missing': 'Why it is not in service; null: it is open.',
    'LibraryBase.systems': 'The z/OS systems that use it; only on a server that names them.',
    'LibraryBase.storage': 'null while it is not in service.',
    'LibraryBase.disk': 'Only when the server looks at the space of its folders; null while the '
                        'library is not in service.',
    'LibraryBase.image_scrub': 'The periodic check of its images; null: it is off (image_scrub).',
    'LibraryBase.mount_slots': 'How many volumes it can have mounted at once.',
    'LibraryBase.scratch': 'Volumes by status; {} while the library is not in service, or when '
                           'its state could not be read at the start.',
    'LibraryBase.scratch_media': 'By medium (MEDIA1 to MEDIA4); null while it is not in service.',
    'LibraryBase.scratch_state': 'The worst medium; null of one that DFSMSrmm manages.',
    'LibraryBase.quarantine_days': 'How long a replaced image is kept; null: until a person '
                                   'removes it.',
    'LibraryBase.capacity': 'Bytes of a volume, by medium.',
    'LibraryBase.capacity_ibm': 'The same of a real cartridge.',
    'LibraryBase.cloud': 'Its settings; null: it has none.',
    'LibraryBase.mount_hash': 'How many write mounts read the whole image and how many did not '
                              'have to; absent while the library is not in service.',
    'LibraryBase.fsyn': 'What its commits wrote; absent while the library is not in service.',
    'Library.units': 'Ranges: "0800-081F".',
    'LibraryDetail.media': 'Volumes by cartridge.',
    'Missing.text': 'English, for a person.',
    'Disk.refuse_scratch_percent': 'From this used percent on the library takes no new scratch '
                                   'mounts; null: it always does.',
    'Disk.refusing_scratch': 'It takes none now.',
    'Disk.error': 'Only when it is unknown: why.',
    'ImageScrub': 'What a check of the images has seen; null: not known, as all of a library that '
                  'is not in service.',
    'ImageScrub.days': 'An image is read again after these.',
    'ImageScrub.mb_per_second': 'The rate, of the whole server.',
    'ImageScrub.checked': 'Volumes whose image was read at least once.',
    'ImageScrub.never_checked': 'Volumes with an image to read that it has not read yet; without '
                                'the retained ones and those that are only in the cloud.',
    'ImageScrub.oldest': 'When the image that has waited longest since its last check had it.',
    'ImageScrub.mismatches': 'Volumes whose image was not what was written.',
    'ImageScrub.last_mismatch': 'The last image that was not, also when its volume is good now.',
    'ImageScrub.reading': 'The volume whose image it reads now.',
    'ImageScrub.first_round': 'It has not been once through the library yet.',
    'ImageScrub.late': 'The oldest check is older than twice the days; never in the first round.',
    'Medium.scratch': 'null: the server does not know.',
    'Medium.threshold': 'It is low under this; null in a library that DFSMSrmm manages.',
    'Medium.threshold_default': 'Nobody set it by hand.',
    'LibraryCloud.evict': 'null: an image leaves the disk only by order.',
    'Unit.device': 'Four hexadecimal digits.',
    'Unit.system': 'Only on a server that names its z/OS systems: two may have the same number.',
    'Unit.session': 'z/OS has it online here.',
    'System.addresses': 'Where it may connect from; []: from anywhere.',
    'System.shared': 'Its libraries that other systems use too.',
    'System.last_helo last_helo_device peer': 'Its last connection: when, which unit and from '
                                              'where.',
    'Systems.etp2_tls': 'The TLS of the port where z/OS connects; null: that port is in clear.',
    'System.tls': 'How it may connect: off, in clear; optional, either way; required, over TLS '
                  'with its certificate.',
    'System.tls_names': 'The names that its certificate may have.',
    'System.sessions_tls sessions_plain': 'Its live sessions of each kind, its control one '
                                          'included.',
    'System.certificate': 'The one it showed last since the start.',
    'System.tls_refused': 'The last time that it, or who said to be it, was refused for its TLS, '
                          'or that its handshake failed.',
    'Etp2Tls.certificate': 'The one that this server shows to z/OS.',
    'Etp2Tls.client_cas': 'Those that sign the certificates of the z/OS systems.',
    'Etp2Tls.handshakes handshakes_failed': 'Since the start.',
    'Etp2Tls.not_taken': 'The files changed and do not serve, and why: the ones before go on. '
                         'null: those that are there are in use.',
    'ZosCertificate.sha256': 'Its fingerprint, 64 hexadecimal digits.',
    'ZosCertificate.days_left': 'Under 0: it has expired.',
    'Config.age': 'Seconds since it was loaded: more than a few, a folder does not answer.',
    'SavedLibrary.running': 'The server has it now.',
    'SavedLibrary.pending': 'What waits for the restart: new, deleted, or the names of what '
                            'differs.',
    'SavedLibrary.systems': 'Only of a library that names them.',
    'SavedLibrary.storage': 'null: what the system says that it is.',
    'SavedLibrary.scratch_threshold': 'By medium; null: the defaults.',
    'NewLibrary.devices': 'One unit "0900", one range "0800-081F" or a list of units.',
    'NewLibrary.library_id': 'Five of 0-9 A-F, in upper case; without it, none.',
    'NewLibrary.drive_type': 'Without it, 3480.',
    'NewLibrary.standalone': 'Without it, DFSMSrmm manages it.',
    'NewLibrary.systems': 'Only on a server that names its z/OS systems, and needed when they are '
                          'several.',
    'NewLibrary.storage': 'Without it, what the system says that the folder is.',
    'NewLibrary.capacity': 'Bytes by medium (MEDIA1 to MEDIA4); without it, those of a real '
                           'cartridge.',
    'NewLibrary.capacity_bytes': 'One for every medium; "capacity" is preferred.',
    'NewLibrary.capacity_mode': 'What is counted: the bytes on the device (without it) or those '
                                'of the channel.',
    'NewLibrary.max_block': 'Bytes; without it, the longest of the type of drive.',
    'NewLibrary.require_vol1': 'A mounted volume must have its own label; without it, true.',
    'NewLibrary.scratch_threshold': 'By medium, of a stand-alone library; without it, the '
                                    'defaults.',
    'LibraryPatch': 'At least one; what it does not name stays as it is.',
    'LibraryPatch.library_id drive_type devices systems capacity_mode max_block require_vol1':
        'As when a library is created.',
    'LibraryPatch.storage': 'null: what the system says that the folder is.',
    'LibraryPatch.capacity': 'All of them; null: those of a real cartridge.',
    'LibraryPatch.capacity_bytes': 'null: those of a real cartridge.',
    'LibraryPatch.scratch_threshold': 'All of them; null: the defaults.',
    'LibraryChanged.restart_required': 'It holds from the next start of the server.',
    'Volumes.counts': 'By state, before the filter.',
    'Volumes.ledgers_age': 'Of a stand-alone library: seconds since its folder said which volumes '
                           'are retained; null: never.',
    'Volumes.places_age': 'Seconds since its folder said where each image is; null: never, or '
                          'nothing of it is in a cloud.',
    'Volumes.total': 'The volumes of the filter, before offset and limit.',
    'Volume.state': 'What it is now: its status, or what stands before it.',
    'Volume.status': 'What the library says of it.',
    'Volume.since source': 'When its status was set and by what, or when the last mount that wrote '
                           'on it began to; absent when nobody ever set it.',
    'Volume.mode': 'Only while it is mounted.',
    'Volume.system': 'Only on a server that names its z/OS systems, while it is mounted or '
                     'reserved: which one has it.',
    'Volume.reason': 'Only of a retained volume.',
    'Volume.dirty ledger': 'Only of a retained volume of a stand-alone library, as in /retained.  '
                           'dirty: the digest, when its write was cut.',
    'Volume.place': 'Where its image is; null: it is not known, or nothing of the library is in a '
                    'cloud.',
    'Volume.copied_at': 'When its current copy was made.',
    'NewVolumes': 'A range; in a stand-alone library, a first one and how many, or a list, too.',
    'Units.jobs': 'Whether who asks may see jobs, users and data sets (audit.read); if not, they '
                  'are null.',
    'UnitNow.system': 'null: the server does not name its z/OS systems.',
    'UnitNow.session': 'z/OS is connected for this unit.',
    'UnitNow.volume': 'The tape that is mounted.',
    'UnitNow.working': 'The order of z/OS that is being served.',
    'UnitNow.use': 'The mount of now; null while no tape is mounted, or when the server has not '
                   'been told of it.',
    'UnitNow.last_use': 'The mount before it.',
    'UnitNow.waiting': 'A mount that z/OS asks for again and again until it can be done.',
    'UnitNow.refused': 'The last mount that was refused, if none was done after it.',
    'Use.since ended': 'When it was mounted and unloaded; null: not known, or not yet.',
    'Use.how': 'unloaded, or lost: its session ended before the unload.',
    'Use.job_from': 'Who said the job: mount, z/OS with the mount; open, with the opening of a '
                    'file; before, it goes on with the mount before it.  null: nobody has said it '
                    'yet, and the job is not known until it opens a file.',
    'Use.opens': 'The files opened so far.',
    'Use.moving moved_at': 'What was moved last, and when.',
    'Use.bytes_written bytes_read': 'Not compressed.',
    'Use.job jobid user': 'null: not known, or who asks may not see it.',
    'Use.step procstep dsn file open opened': 'Of the last file that was opened: z/OS says them a '
                                              'second or two later, and never with the mount.',
    'Asked.text': 'What z/OS was answered.',
    'Asked.job jobid user': 'null: z/OS did not say it, or who asks may not see it.',
    'Waiting.why': 'recall, its image comes from the cloud; image, it is being read by the server; '
                   'library, its library is not in service.',
    'Found.total': 'The volumes that begin so, before offset and limit.',
    'Found.libraries_missing': 'Those that are not in service: the state of their volumes is null.',
    'FoundVolume.status state': 'As in the volumes of a library.',
    'Cards.jobs': 'As in Units.',
    'Cards.cards': 'One for each library that has a volume of that name.',
    'Card.unknown': 'The parts that are null because they are not known now, by name, and why: '
                    'library, it is not in service; folder and journal, its folder does not '
                    'answer or cannot be read; busy, there was no time left to look at it, for '
                    'others were asking or another folder took it, and to ask again is enough; '
                    'permission, who asks may not see it; off, the server does not do it.',
    'Card.use waiting': 'The mount of now, and those that wait for this volume.',
    'Card.older': 'The images that its library keeps in quarantine, the last first.',
    'Card.copies': 'Those in the cloud, the current one first.',
    'Card.ledger reason reason_code remedies': 'Only of a retained volume, as in /retained.',
    'Card.check': 'The last time that the scrub read its image whole; null: never.',
    'Sizes.capacity_counts': 'What fills the tape: its stored bytes or its used ones.',
    'Sizes.stored_bytes': 'Of its image, compressed as it is; of its copy in the cloud when it is '
                          'only there.',
    'Sizes.used_bytes': 'What z/OS wrote on it, not compressed; null: not known.',
    'Sizes.used_at': 'When its image was used last.',
    'Checked.current': 'Whether its image is still the one that was checked; false: it was '
                       'written later; null: not known.',
    'OlderImage.event': 'Why it was put there.',
    'OlderImage.image': 'false: the folder is there, without an image.',
    'CloudCopy.checked_at': 'When it was last read back whole.',
    'Looked.truncated': 'There is older audit that was not looked at: the time of the search was '
                        'over, or, with away, it came to a month that is not here.',
    'Looked.down_to': 'The oldest record that was looked at; null: none was.',
    'Looked.away': 'The months (YYYYMM) for which it stopped: they were archived and are not here, '
                   'or cannot be read.  To ask for fewer days brings none of them.',
    'CardFiles': 'The files on the tape, by what z/OS said when it opened them; not by its labels.',
    'CardFiles.known': 'whole; part, those of before are not in the audit that was looked at; '
                       'doubtful, after its last write the tape went back to an older image, or a '
                       'program that opened it to read and write (INOUT) may have written.',
    'CardFiles.count': 'Of these, the last 200 are given.',
    'CardFile.blocks result': 'Of the program that wrote it last; null: it did not end, or z/OS '
                              'did not say it.',
    'CardFile.created written': 'When it was opened to be written, first and last; created is null '
                                'when only something was added to it.',
    'CardMounts.rows': 'The last ones, the newest first; not the one of now.',
    'CardMount': 'A mount with no line of its own (of a server of before, or one that ended '
                 'suddenly) has only its job and "opened".',
    'Totals.age': 'Seconds since the folder of the library was listed; null: it has not been.',
    'Totals.bytes images': 'Of the images that are on the disk.',
    'Totals.idle': 'Those that are not scratch, the least recently used first.',
    'Totals.unknown': 'As in Card.',
    'Growth.days': 'The days with a mount, of the last 31.',
    'Growth.from': 'The end of the oldest mount that is added.',
    'Growth.truncated away': 'As in the audit of a card (Looked).',
    'GrowthDay.grown_bytes': 'What its mounts left on the disk, less what they took away.',
    'Usage.by': 'What makes a row.',
    'Usage.count': 'The rows that there are, before limit.',
    'Usage.from': 'The end of the oldest mount that has a line of use in what was read; null: '
                  'none has.',
    'UsageSum.volumes': 'How many different tapes.',
    'UsageSum.seconds': 'Of unit, from the mount to the unload.',
    'UsageSum.first last': 'The first mount and the last unload.',
    'UsageRow.job jobid user system library device volume day': 'When "by" has it.',
    'VolumeRange': '1000 volumes at most in a stand-alone library, 10000 in another.',
    'VolumeRange.media': 'Without it, the first one of the type of drive.',
    'VolumeCount.media': 'Without it, the first one of the type of drive.',
    'VolumeCount.count': '1 to 1000.',
    'VolumeList.volumes': '1 to 1000.',
    'VolumeList.media': 'Without it, the first one of the type of drive.',
    'VolumesAdded': 'The first shape in a library that DFSMSrmm manages, the second in a '
                    'stand-alone one.',
    'VolumesConfigured.existing': 'The volumes that had an image already.',
    'VolumesRegistered.scratch': 'How many of them are scratch now.',
    'ScratchOrder.since': 'That of the volume when it was seen (null: it had none): 409 if it is '
                          'another now, as after a job writes on it.  Without it, it is not '
                          'looked at.',
    'VolumeFresh': 'It has a new image.',
    'VolumeFresh.quarantine': 'The folder of the library where the old one is.',
    'Verified.detail': 'Why it is not ok; empty when it is.',
    'CloudOrdered.position': 'In the queue; null: it began.',
    'Retained.libraries_missing': 'Those that are not in service: what they retain is not '
                                  'known until they are, and it is not in volumes.',
    'RetainedVolume.reason': 'English, for a person.',
    'RetainedVolume.reason_code': 'The same, for a program.',
    'RetainedVolume.device': 'The unit that still has it.',
    'RetainedVolume.system': 'Only on a server that names its z/OS systems: which one has it, or '
                             'null.',
    'RetainedVolume.ledger': 'null: it was never mounted.',
    'RetainedVolume.remedies': 'What can be asked for now: back to its last committed file, '
                               'released, replaced at once (stand-alone), its replacement ordered '
                               '(DFSMSrmm), or that order cancelled.',
    'Ledger': 'What the server knows of what was written.',
    'LedgerState.digest': 'It names this state in an order: 64 hexadecimal digits.',
    'LedgerState.before': 'The state before the write that was cut.',
    'LedgerState.uncommitted': 'Something was written after the last commit.',
    'LedgerState.torn': 'Its last line was cut.',
    'LedgerState.rollback': 'It may go back to its last committed file: the view of the rollback '
                            'says.',
    'LedgerState.replacement': 'Only in /retained and of a library that DFSMSrmm manages; null: '
                               'it cannot be read now.',
    'Damage.last': 'It is the last line.',
    'Replacement': 'Who replaces it once DFSMSrmm releases it.',
    'Replacement.agent': 'The agent of the library is on: without it nobody does it.',
    'Replacement.by': 'flow: by itself; order: an operator asked for it; null: nobody.',
    'Replacement.operator since': 'Of the order.',
    'Replacement.step': 'The last one done in DFSMSrmm.',
    'Replacement.waiting': 'What stops it.',
    'Replacement.cancel': 'The order can still be cancelled.',
    'ReplaceOrder.cancel': 'The order is cancelled; without it, it is given.',
    'ReplaceDone': 'Of a stand-alone library, the volume replaced; of another, its order '
                   'cancelled.',
    'ReplacementOrdered.already': 'It was: the operator and the time are the first ones.',
    'ReplacementCancelled.marked': 'DFSMSrmm has the mark; null: it may.',
    'ReplacementCancelled.commands': 'Those of DFSMSrmm that leave it as it was, in their order.',
    'RmmLeft': 'What the server left in DFSMSrmm, and the commands that put it back, in their '
               'order.',
    'ReleaseOrder.discard_uncommitted': 'What was written after the last commit is given up, and '
                                        'the job that wrote it has ended; without it, 409 when '
                                        'there is any.',
    'ReleaseOrder.overwritten_returns': 'The first of the files that come back, as the 409 says; '
                                        'without it, 409 when there are any.',
    'Released.state': 'The one that was released.',
    'Released.quarantine': 'The folder of the library where the old ledger is.',
    'OpenRange': 'Files that the cut write was going over.',
    'OpenRange.to': 'null: up to the last one.',
    'OpenRange.known': 'false: where it began is not known, and it is the worst case.',
    'Range': 'Files that the cut write was going over.',
    'Range.known': 'false: where it began is not known, and it is the worst case.',
    'TapeFile.name': 'Of its label: the last 17 characters of the data set name.',
    'TapeFile.complete': 'Its end labels are there.',
    'TapeFile.returns': 'The cut write was going over it.',
    'RollbackBase.files': 'Those that stay: the last ones, of files_total.',
    'RollbackBase.lost': 'What was written after the last commit.',
    'RollbackBase.resumed': 'It goes on with one that was cut.',
    'RolledBack.quarantine': 'The folder of the library where the cut image is.',
    'RollbackOrder.writer_ended': 'Who asks says that the job that wrote it has ended.',
    'RollbackOrder.overwritten_returns': 'The "from" of the view; without it, 409 when it has one.',
    'Lost.blocks tapemarks bytes': 'null: they were only in memory.',
    'Lost.more': 'The names of the other files that are lost.',
    'RestoreRefused.newer_image': 'The volume was written since: the SHA-256 of what it has now, '
                                  'to be named in the order that sends it to quarantine.',
    'Quarantine.quarantine_days': 'After how many days a folder is deleted; null: none ever is.',
    'Quarantine.age': 'Seconds since the folder of the library said it.',
    'Quarantine.count bytes': 'Of all that the library has in quarantine.',
    'Quarantine.last_purge': 'null: none since the server started.',
    'QuarantineFolder.event': 'What put it there: a return to scratch, a replacement, going back '
                              'to the last committed file, a release, a restore, or something '
                              'that this server does not know.',
    'QuarantineFolder.image': 'It has the image of the volume; if not, only its ledger, or the '
                              'image is in the cloud.',
    'QuarantineFolder.dataset': 'Of the label of its first file: the last 17 characters of the '
                                'data set name.',
    'QuarantineFolder.delete_at': 'null: it has no date; stays says why.',
    'QuarantineFolder.stays': 'OFF: quarantine_days is not set; ORDER: an order of the volume has '
                              'not ended; UNREAD: a journal cannot be read; UNCOUNTED: its days '
                              'begin at the next purge; OTHER: nothing deletes it.',
    'LastPurge.failed': 'The folders whose days are over and that it could not delete.',
    'RestoreView.written': 'It is not empty: it has data, or its image is in the cloud.  An old '
                           'image comes back only by naming the image of now.',
    'RestoreView.in_place': 'No mount has written on it since it was returned to scratch, and it '
                            'still has what it had: that did not go to quarantine, and only '
                            'DFSMSrmm and the catalog have to be put right.',
    'RestoreView.image': 'What the volume has now; null: it was never used.',
    'RestoreView.can': 'One of the folders can come back now.',
    'RestoreView.why': 'Why none can.',
    'RestoreView.pending': 'An order that began and has not ended: the same one, asked again, '
                           'ends it.',
    'RestoreView.rmm_agent': 'The server itself takes the volume out of scratch in DFSMSrmm, and '
                             'holds it.',
    'RestoreFolder.where': 'cloud: the disk has only its ledger, and the first mount brings the '
                           'image back.',
    'RestoreFolder.files': 'The last ones, of files_total; none are known of an image in the '
                           'cloud.',
    'RestoreFolder.stays': 'As in the listing of the quarantine.',
    'RestoreFile.sequence': 'The data set sequence number of its label.',
    'RestoreFile.name': 'Of its label: the last 17 characters of the data set name.',
    'RestoreFile.dsn': 'The whole name, by the audit journal; null: it does not say.',
    'RestoreFile.more_volumes': 'The data set is also in other volumes.',
    'ZosSteps': 'The commands of z/OS, in their order: before the restore and after it.  A word in '
                'small letters (dsn, n, days) is to be filled in.  With DELETEDATASET and '
                'ADDDATASET when the volume had a later use, whose data sets DFSMSrmm has: one '
                'ADDDATASET for each file, in this order and with none left out.  Of an image '
                'that is only in the cloud its files are not known: the form of each command.',
    'ZosSteps.by_hand': 'The data sets that have no command here: the whole name is not known, or '
                        'they are in more volumes.',
    'RestoreOrder.folder': 'One of the view.',
    'RestoreOrder.newer_image': 'The SHA-256 of the image that it has now, which goes to '
                                'quarantine in its turn; without it, 409 when it is not empty.',
    'Restored.quarantine': 'The folder of the library where what the volume was is.',
    'Restored.resumed': 'It ended one that was half way.',
    'Restored.zos': 'null: of one that was half way it is not known.',
    'Cloud.queue': 'The first ones, of queue_total.',
    'CloudLibrary': 'One that has "cloud", or a volume with a copy.',
    'CloudLibrary.copy_after_minutes behind_hours': 'null: the library has no "cloud" now.',
    'CloudLibrary.places': 'How many images are in each place; null: not known.',
    'CloudLibrary.oldest': 'The closed volume that has waited longest for its copy.',
    'CloudLibrary.check': 'The last look at what the bucket has; null: not one yet.',
    'Queued.next': 'When it is tried again.',
    'BucketCheck.unknown': 'Objects that this server does not know.',
    'Alerts.age': 'Seconds since the server last looked; null: not once yet.',
    'Alerts.heartbeat_minutes': 'Each destination is told every so many that the server is '
                                'alive; 0: never.',
    'Alerts.recent': 'The last ones that ended since the server started.',
    'Alerts.deliveries': 'The last messages since the server started.',
    'Alerts.muted': 'Those that the configuration turns off.',
    'Alert.key': 'The same one while the alert lasts.',
    'Alert.text': 'English, for a person.',
    'Destination.target': 'Scheme, machine and port only.',
    'Destination.confirms': 'It says that a message arrived.',
    'Destination.dropped': 'Alerts that ended and that it never heard of.',
    'AlertTestQueued.n': 'Its number in the deliveries of /alerts.',
    'Audit.scanned': 'The lines that were read.',
    'Audit.truncated': 'The time of the page was over before its limit: there may be more, from '
                       'next on.',
    'Audit.next': 'The cursor of the page after this one; null: this is the last.',
    'Audit.away': 'The months (YYYYMM) of what was asked for that were archived and are not here, '
                  'or cannot be read.',
    'AdminLog.scanned truncated next away': 'As in Audit.',
    'AuditRecord': 'START and END, a data set opened and closed; GAP, records that z/OS lost; '
                   'USE, a mount that ended, with its bytes; JOURNAL, a word on the journal '
                   'itself; FOREIGN_VOLUME, IN_USE_ELSEWHERE and REMOUNT_LOOP, mounts that the '
                   'server refused; TLS_REFUSED, a session that it refused for its TLS; '
                   'TLS_SESSION, the first one of a system with a certificate.  The other keys '
                   'depend on it.',
    'AuditRecord.received': 'When the server wrote it.',
    'AuditRecord.previous': 'The hash of the line before it.',
    'AuditRecord.system': 'Only on a server that names its z/OS systems.',
    'AuditRecord.device volume': 'In all but JOURNAL (GAP has no volume).',
    'AuditRecord.volume_raw': 'Only when what z/OS sent is not a VOLSER: volume is then null.',
    'AuditRecord.time': 'In START, END and GAP: when it was, by z/OS.',
    'AuditRecord.job jobid user': 'In START, END and USE, null when z/OS could not say it; in '
                                  'REMOUNT_LOOP, when z/OS did.',
    'AuditRecord.step procstep dsn file': 'In START and END; null when z/OS could not say it.  '
                                          'step and dsn, in USE too: of its last opening.',
    'AuditRecord.vseq mgen func open': 'In START and END: the volume sequence, the tape data set, '
                                       'what was being done and how it was opened.',
    'AuditRecord.via epoch seq': 'In START, END and GAP: how it came and its number there.',
    'AuditRecord.result blocks': 'In END.',
    'AuditRecord.code rsn': 'In an END that is an ABEND; null: not known.',
    'AuditRecord.lost': 'In GAP: how many.',
    'AuditRecord.note': 'In JOURNAL, and in the GAP that the server itself found.',
    'AuditRecord.peer': 'In TLS_REFUSED and TLS_SESSION: where it came from.',
    'AuditRecord.reason': 'In TLS_REFUSED: what z/OS was told.',
    'AuditRecord.tls sha256': 'In TLS_SESSION, and in a TLS_REFUSED that came over TLS: its '
                              'version and cipher, and the fingerprint of its certificate.',
    'AuditRecord.owner library': 'In FOREIGN_VOLUME: the systems and the library that have it.  '
                                 'library, in USE too: of the unit.',
    'AuditRecord.mode opens mounted ended seconds': 'In USE: how it was mounted, how many files '
                                                    'were opened, and its time in the unit.',
    'AuditRecord.bytes_written bytes_read blocks_written blocks_read':
        'In USE: what z/OS wrote and read, not compressed.',
    'AuditRecord.image_bytes grown_bytes': 'In USE: of its image at the end, and how much more '
                                           'than when it was mounted; null: not known.',
    'AuditRecord.how': 'In USE: unloaded, or lost, its session ended before the unload.',
    'AuditRecord.resumed': 'In USE: it goes on with the mount of a line before it, and is not one '
                           'more.',
    'AuditRecord.holder holder_device': 'In IN_USE_ELSEWHERE: the system and the unit that have '
                                        'it.',
    'AuditRecord.cycles cooldown_s': 'In REMOUNT_LOOP: the mounts, and the seconds it is refused.',
    'AuditRecord.label': 'In REMOUNT_LOOP, when z/OS said it: the type of label of the mount.',
    'AdminEntry.operator': 'The user, or the name given with the single token; "-": none.',
    'AdminEntry.key': 'The API key that it was asked with; null: a session or the single token.  '
                      'Absent in a line of a login, of a tool or of an earlier version.',
    'AdminEntry.request': 'The body, without secrets.',
    'AdminEntry.result': 'The answer, or {"error"}.',
    'KeyUsed.name': 'null: it was made with a tool of the server.',
    'Session.session': 'It goes in "Authorization: Bearer".',
    'Key.id': 'The first digits of its SHA-256.',
    'Key.name': 'null of one that was made with a tool of the server.',
    'Key.expires': 'null: it has no end.  One made with a tool of the server has one only while '
                   'another takes its place.',
    'Refused.change_password': 'Only when the user has to change the password before anything '
                               'else: given, somebody else set it; expired, it is too old.',
    'Me.change_password': 'Why the user has to change the password before anything else: given, '
                          'somebody else set it; expired, it is too old; null: it has not.',
    'Me.min_password': 'The least characters of a password in this server.',
    'NewKey.days': '1 to 365; without it, 90.',
    'NewKey.password': 'That of the user, again.',
    'KeyCreated.key': 'The key itself, only now.',
    'User.lock': 'user: for everyone, some minutes; address: from the addresses that failed.',
    'User.tool_keys': 'Those of its keys that were made with a tool of the server.',
    'User.change_password': 'Why it has to change the password at its next entrance, as in Me.',
    'NewUser.password': 'As many characters as min_password of Me says, or more; the user changes '
                        'it at the first entrance.',
    'UserPatch': 'At least one.',
    'UserPatch.roles active': 'Without it, it stays as it is.',
    'UserPatch.password': 'The user changes it at the next entrance, and the keys that it made for '
                          'itself end too.  Without it, it stays.',
    'UserPatch.unlock': 'true lifts the locks for too many failed logins.',
    'UserPatch.revoke_keys': 'true ends all its keys.',
    'Peer.url': 'scheme://machine[:port]',
    'Ha': 'The first shape before the node has its lease.',
    'HaLease.permit_seconds': 'For how long it may write without renewing.',
    'HaLease.echo': 'What it last read of each other node.',
    'HaLease.fence': 'Why it may write no more; null: it may.',
    'HaLease.drain': 'The last one; null: none.',
    'HaLease.standbys': 'The nodes that can take over now.',
    'HaOrigin': 'What it had before, and how it got it.',
    'HaOrigin.operator powered_off fenced silence': 'Only when an operator said that the other '
                                                    'node was down.',
    'Status.drain': 'A planned restart or stop of the server that waits for its moment; null: none, '
                    'or a node of a pair, which has its own (GET /ha).',
    'DrainSummary.mounted': 'null: it has not looked yet.',
    'ServerDrain.started': 'When this server started; an order that has it is not taken by the '
                           'server that comes after.',
    'ServerDrain.supervisor': 'Who starts it again, as it says; null: nobody that is known.',
    'ServerDrain.jobs': 'Whether who asks may see the jobs and the users of the tapes '
                        '(audit.read); if not, they are null.  Always false in the answer of an '
                        'order.',
    'ServerDrain.drain': 'The last one; null: none since the start.',
    'RestartEstimate': 'How long the mounts of z/OS would wait for a restart, by what the last '
                       'start took and the volumes added since.',
    'RestartEstimate.volumes_added': 'Those of the saved configuration that the last start did not '
                                     'open: the next one reads each of them.',
    'RestartEstimate.refused': 'Why a restart that is asked for now, without "anyway", is refused; '
                               'null: it is not.',
    'RestartEstimate.limit_seconds': 'More than this does not fit: a mount that waits longer '
                                     'than 30 seconds fails.',
    'RestartEstimate.delay_seconds': 'Of its supervisor; null: there is none.',
    'PlannedEnd.state': 'RUNNING, it waits; ENDING, the server ends now.  In any other the server '
                        'goes on, and nothing was forced.',
    'PlannedEnd.mounted': 'null: it has not looked yet.',
    'PlannedEnd.waiting_for': 'The volumes mounted in its last look, the oldest first; 32 at most.',
    'PlannedEnd.orders': 'The orders of this API in course in its last look, "METHOD path": they '
                         'are waited for too; 10 at most.',
    'PlannedEnd.recalls': 'The recalls from the cloud that a mount or an operator waited for in '
                          'its last look: they are not waited for, and the next server begins '
                          'them again when they are asked for; 32 at most.',
    'PlannedEnd.mounts_waiting': 'Mounts of z/OS that the server holds now.',
    'PlannedEnd.answer': 'English, for a person.',
    'PlannedEnd.note': 'What who asked has to know; English.',
    'MountedFor.job jobid user': 'As the mount said; null: it did not, or who asks may not see it.',
    'MountedFor.system': 'Only on a server that names its z/OS systems.',
    'ServerDrainOrder.action': 'restart: who supervises the server starts it again at once.  stop: '
                               'it leaves it stopped.',
    'ServerDrainOrder.deadline_seconds': '1 to 86400; without it, 600.  Then nothing is forced: '
                                         'the server goes on.',
    'ServerDrainOrder.hold_seconds': '0 to 10, how long new mounts wait in each try; without it, 0.',
    'ServerDrainOrder.started': 'That of GET /server/drain: refused by a server that started '
                                'later, which is how an order that is sent twice is done once.',
    'ServerDrainOrder.anyway': 'A restart although nobody is known to do it, it would take too '
                               'long, or it takes in changes that ETAPESRV has to be stopped for; '
                               'without it, false.',
    'HaDrain.mounted': 'null: it has not looked yet.',
    'HaDrain.to': 'The node that takes over.',
    'HaDrain.standbys': 'Absent when it was released at once.',
    'HaDrain.how': 'Only once it is being released.',
    'HaDrainOrder.deadline_seconds': '1 to 86400; without it, 600.',
    'HaDrainOrder.hold_seconds': '0 to 10, how long new mounts wait in each try; without it, 0.',
    'HaDrainOrder.stop': 'The service stops, and no other node is needed; without it, false.',
    'HaReleaseOrder.deadline_seconds': '1 to 86400; without it, 600.',
    'HaReleaseOrder.hold_seconds': '0 to 10, how long new mounts wait in each try; without it, 0.',
    'HaReleaseOrder.force': 'At once, whatever is mounted; without it, false.',
}

# What a route is.  answers: {status: a type of SCHEMAS}; errors: those that it
# has and not every one like it (_errors); body: the shape of its request, with
# "?" when it may have none; query: those of PARAMETERS.
Operation = namedtuple('Operation', 'name text answers errors body query', defaults=('', None, ''))
VOLUME = '/libraries/{library}/volumes/{volume}/'
# What the audit and the changes can be asked for, as a page and as a file (design 189).
OF_THE_AUDIT = 'since until ofDevice ofVolume ofJob ofEvent ofSystem ofLibrary ofDataSet order'
OF_THE_CHANGES = 'since until by ofMethod ofStatus refused order'
# What the report of use can be asked for, as a page and as a file (design 190).
OF_THE_USE = ('addedBy mountsSince mountsUntil ofJob ofJobid ofUser ofSystem ofLibrary ofDevice '
              'ofVolume')
OPERATIONS = {
    'GET /health': Operation('getHealth', 'The process answers.', {200: 'Health'}),
    'GET /ready': Operation(
        'getReadiness', 'Whether the server can serve tapes now.',
        {200: 'Ready', 503: 'NotReady|Error'}),
    'GET /auth': Operation('getAuthMode', 'How this server is entered.', {200: 'AuthMode'}),
    'POST /login': Operation(
        'login', 'Open a session, which ends after 30 minutes without use.',
        {200: 'Session'}, '401 409 423', 'Login'),
    'GET /status': Operation(
        'getStatus', 'The server in one look: what it serves and what is wrong.', {200: 'Status'}),
    'GET /metrics': Operation(
        'getMetrics', 'The metrics, as a page of text for a monitor; also at /metrics.  The token '
        'of the metrics, if there is one, opens this and nothing else.', {200: 'str'}),
    'GET /openapi.json': Operation('getOpenApi', 'This document.', {200: '{any}'}),
    'GET /alerts': Operation(
        'getAlerts', 'The alerts: active, ended, where they are sent and what came of it.',
        {200: 'Alerts'}),
    'POST /alerts/test': Operation(
        'testAlert', 'Queue a test message to a destination.',
        {202: 'AlertTestQueued'}, '404 409 429', 'AlertTest'),
    'GET /libraries': Operation('listLibraries', 'Every library.', {200: 'Libraries'}),
    'GET /libraries/{library}': Operation(
        'getLibrary', 'A library with its units.', {200: 'LibraryDetail'}),
    'GET /devices': Operation(
        'listDevices', 'Every unit and what it has mounted.', {200: 'Devices'}),
    'GET /systems': Operation(
        'listSystems', 'The z/OS systems that the configuration names, if it names any.',
        {200: 'Systems'}),
    'GET /libraries/{library}/volumes': Operation(
        'listVolumes', 'The volumes of a library, in the order of their names.',
        {200: 'Volumes'}, '400', query='inState prefix offset volumesLimit'),
    'GET /units': Operation(
        'listUnits', 'What each unit does now: its tape, its job, since when, its bytes and what '
        'waits.', {200: 'Units'}),
    'GET /volumes': Operation(
        'findVolumes', 'The volumes of every library whose name begins so.',
        {200: 'Found'}, '400', query='startsWith offset foundLimit'),
    'GET /volumes/{volume}': Operation(
        'getVolumeCard', 'Everything that is known of a tape: state, sizes, files, mounts, copies '
        'and checks.', {200: 'Cards'}, '400'),
    'GET /libraries/{library}/totals': Operation(
        'getLibraryTotals', 'The tapes of a library added up, the biggest, the least used and what '
        'it grows.', {200: 'Totals'}, '400', query='top'),
    'GET /usage': Operation(
        'getUsage', 'The use of the tapes added up: mounts, time of unit and bytes, by job, user, '
        'system or what is asked.', {200: 'Usage'}, '400 429', query=f'linesLimit {OF_THE_USE}'),
    'GET /export/usage': Operation(
        'exportUsage', 'The same as a file, in CSV; 409 when it would not be whole.',
        {200: 'str'}, '400 409 429', query=f'rowsLimit separator {OF_THE_USE}'),
    'GET /retained': Operation(
        'listRetained', 'The volumes that the server keeps out of service, and what can be done '
        'with each.', {200: 'Retained'}),
    'GET /config': Operation(
        'getSavedConfig', 'The libraries as they are in the configuration file, and what waits '
        'for a restart.', {200: 'Config'}, '409'),
    'GET /setup': Operation(
        'getSetupFiles', 'What the installer left for the z/OS side.', {200: 'Setup'}),
    'GET /cloud': Operation(
        'getCloud', 'The copies in the cloud: the store, the transfers and the queue.',
        {200: 'Cloud'}),
    'POST /cloud/pause': Operation(
        'pauseCloudCopies', 'Stop the copies; what a job waits for keeps coming.',
        {200: 'Paused'}, '409'),
    'POST /cloud/resume': Operation(
        'resumeCloudCopies', 'Go on with the copies.', {200: 'Paused'}, '409'),
    f'POST {VOLUME}copy': Operation(
        'copyVolume', 'Copy the image to the cloud now.', {202: 'CloudOrdered'}, '409'),
    f'POST {VOLUME}recall': Operation(
        'recallVolume', 'Bring the image back to the disk.', {202: 'CloudOrdered'}, '409'),
    f'POST {VOLUME}evict': Operation(
        'evictVolume', 'Remove from the disk an image that is in the cloud.',
        {202: 'CloudOrdered'}, '409'),
    'GET /audit': Operation(
        'listAudit', 'The use of the tapes: jobs, data sets and refused mounts, the newest first.',
        {200: 'Audit'}, '400 429', query=f'linesLimit {OF_THE_AUDIT} cursor'),
    'GET /admin-log': Operation(
        'listAdminLog', 'The changes and who asked for them, the newest first.',
        {200: 'AdminLog'}, '400 429', query=f'linesLimit {OF_THE_CHANGES} cursor'),
    'GET /export/audit': Operation(
        'exportAudit', 'The audit as a file, CSV or JSON lines; who asks for it is noted in the '
        'changes.  A file that is cut before its end (its last chunk) is not whole.', {200: 'str'}, '400 429', query=f'format separator {OF_THE_AUDIT} operator'),
    'GET /export/changes': Operation(
        'exportAdminLog', 'The changes as a file, CSV or JSON lines; who asks for it is noted in '
        'them.', {200: 'str'}, '400 429', query=f'format separator {OF_THE_CHANGES} operator'),
    'GET /export/volumes': Operation(
        'exportVolumes', 'The volumes of a library, or of all, as a file, CSV or JSON lines; who '
        'asks for it is noted in the changes.', {200: 'str'}, '400 429',
        query='format separator ofLibrary inState prefix operator'),
    'POST /libraries': Operation(
        'createLibrary', 'Add a library, without volumes, to the configuration.',
        {201: 'LibraryCreated'}, body='NewLibrary'),
    'POST /libraries/{library}/volumes': Operation(
        'addVolumes', 'Add volumes to a library, with their images.',
        {201: 'VolumesAdded'}, '409', 'NewVolumes'),
    f'POST {VOLUME}scratch': Operation(
        'scratchVolume', 'Return a volume of a stand-alone library to scratch.  What it has is '
        'not served again.', {200: 'VolumeFresh'}, '409', 'ScratchOrder?'),
    f'POST {VOLUME}replace': Operation(
        'replaceVolume', 'Replace a retained volume with an empty one: at once in a stand-alone '
        'library; in another it is an order (202), done when DFSMSrmm releases the volume.',
        {200: 'ReplaceDone', 202: 'ReplacementOrdered'}, '409', 'ReplaceOrder'),
    f'POST {VOLUME}verify': Operation(
        'verifyVolume', 'Read the image and compare it with what was committed.',
        {200: 'Verified'}),
    f'POST {VOLUME}release': Operation(
        'releaseVolume', 'Return a retained volume to service as it was last committed.',
        {200: 'Released', 409: 'ReleaseRefused'}, body='ReleaseOrder'),
    f'GET {VOLUME}rollback': Operation(
        'viewRollback', 'What going back to the last committed file would do.',
        {200: 'RollbackView'}, '400 409'),
    f'POST {VOLUME}rollback': Operation(
        'rollbackVolume', 'Take a volume whose write was cut back to its last committed file.',
        {200: 'RolledBack'}, '409', 'RollbackOrder'),
    'GET /libraries/{library}/quarantine': Operation(
        'listQuarantine', 'What the library has in quarantine, the last that came first: from '
        'which event, how much it takes and when it is deleted.', {200: 'Quarantine'}, '400',
        query='ofVolume offset volumesLimit'),
    f'GET {VOLUME}restore': Operation(
        'viewRestore', 'What of a volume can come back from quarantine, and what is to be done in '
        'z/OS before and after.', {200: 'RestoreView'}, '400 409'),
    f'POST {VOLUME}restore': Operation(
        'restoreVolume', 'Take a tape that was returned to scratch by mistake back from '
        'quarantine.  What the volume is now goes to quarantine in its place.',
        {200: 'Restored', 409: 'RestoreRefused'}, body='RestoreOrder'),
    'PATCH /libraries/{library}': Operation(
        'changeLibrary', 'Change a library in the configuration.',
        {200: 'LibraryChanged'}, body='LibraryPatch'),
    'DELETE /libraries/{library}': Operation(
        'deleteLibrary', 'Take a library that has no volumes out of the configuration.  No file '
        'is deleted.', {200: 'LibraryDeleted'}, '409'),
    'GET /me': Operation('getMe', 'Who asks, and what it may do.', {200: 'Me'}),
    'POST /logout': Operation('logout', 'End the session.', {200: 'LoggedOut'}),
    'POST /me/password': Operation(
        'changeMyPassword', 'Change the password.  Every session of the user ends.',
        {200: 'PasswordChanged'}, '409 423', 'PasswordChange'),
    'GET /me/keys': Operation(
        'listMyKeys', 'The API keys of who asks.', {200: 'Keys'}, '403 409'),
    'POST /me/keys': Operation(
        'createMyKey', 'Make an API key, only from a session.',
        {201: 'KeyCreated'}, '403 409 423', 'NewKey'),
    'DELETE /me/keys/{key}': Operation(
        'revokeMyKey', 'End an API key.', {200: 'KeyRevoked'}, '403 409'),
    'GET /users': Operation('listUsers', 'The users.', {200: 'Users'}, '409'),
    'POST /users': Operation('createUser', 'Add a user.', {201: 'UserCreated'}, '409', 'NewUser'),
    'PATCH /users/{user}': Operation(
        'changeUser', 'Change a user, or lift its locks.', {200: 'User'}, '409', 'UserPatch'),
    'GET /users/{user}/keys': Operation(
        'listUserKeys', 'The API keys of a user, with the last use of each.', {200: 'Keys'}),
    'DELETE /users/{user}/keys/{key}': Operation(
        'revokeUserKey', 'End one API key of a user.', {200: 'KeyRevoked'}),
    'GET /peers': Operation(
        'listPeers', 'The other servers that the web of this one shows.', {200: 'Peers'}),
    'POST /peers': Operation('addPeer', 'Register another server.', {201: 'Peer'}, '409', 'Peer'),
    'DELETE /peers/{server}': Operation(
        'removePeer', 'Forget another server.', {200: 'PeerRemoved'}),
    'GET /ha': Operation(
        'getHa', 'The lease of this node.  404: it is not one of a pair.', {200: 'Ha'}, '404'),
    'POST /ha/drain': Operation(
        'drainHa', 'Hand the service over to the other node when nothing is mounted.  Only the '
        'single token.', {202: 'HaDrain'}, '404 409', 'HaDrainOrder?'),
    'POST /ha/release': Operation(
        'releaseHa', 'Stop the service of this node.  Only the single token.',
        {202: 'HaDrain'}, '404 409', 'HaReleaseOrder?'),
    'GET /server/drain': Operation(
        'getServerDrain', 'The planned restart or stop of this server.  409: it is a node of a '
        'pair, which has its own.', {200: 'ServerDrain'}, '409'),
    'POST /server/drain': Operation(
        'drainServer', 'Restart or stop the server at a moment when no volume is mounted, so that '
        'no job fails.', {202: 'ServerDrain'}, '409', 'ServerDrainOrder'),
    'DELETE /server/drain': Operation(
        'cancelServerDrain', 'The server goes on: the planned restart or stop is cancelled.',
        {200: 'ServerDrain'}, '409'),
}

# Those of the routes: {what "query" calls it: (its name, where it goes, its type, its text)}.
PARAMETERS = {
    'library': ('library', 'path', 'str', 'The name of a library.'),
    'volume': ('volume', 'path', 'str', 'A VOLSER.'),
    'key': ('key', 'path', 'str', 'The id of a key.'),
    'user': ('user', 'path', 'str', 'The name of a user.'),
    'server': ('server', 'path', 'str', 'The name of a registered server.'),
    'inState': ('state', 'query', '<SCRATCH,PRIVATE,UNKNOWN,MOUNTED,RETAINED,RESERVED>',
                'Only the volumes in this state.'),
    'prefix': ('prefix', 'query', 'str', 'Only the volumes whose name begins so.'),
    'offset': ('offset', 'query', 'int', 'How many to leave out first; without it, none.'),
    'volumesLimit': ('limit', 'query', 'int', '1 to 1000; without it, all.'),
    'linesLimit': ('limit', 'query', 'int', '1 to 1000; without it, 100.'),
    'since': ('since', 'query', 'str', 'Only what was received from that instant on (ISO 8601, '
              'UTC; a date is its first moment).'),
    'until': ('until', 'query', 'str', 'Only what was received up to that instant (a date is its last '
              'moment: the whole day is in).'),
    'ofDevice': ('device', 'query', 'str', 'Only what is of this unit.'),
    'ofVolume': ('volume', 'query', 'str', 'Only what is of this volume; with a * at the end, of '
                 'those that begin so, as job and dsn.'),
    'ofJob': ('job', 'query', 'str', 'Only what is of this job.'),
    'ofDataSet': ('dsn', 'query', 'str', 'Only what is of this data set.'),
    'ofLibrary': ('library', 'query', 'str', 'Only what is of this library.'),
    'ofJobid': ('jobid', 'query', 'str', 'Only what is of the job of this number.'),
    'ofUser': ('user', 'query', 'str', 'Only what is of the jobs of this user.'),
    'startsWith': ('prefix', 'query', 'str', 'How the name begins, 1 to 6 characters; it has to '
                   'be given.'),
    'foundLimit': ('limit', 'query', 'int', '1 to 1000; without it, 50.'),
    'rowsLimit': ('limit', 'query', 'int', '1 to 1000; without it, 1000.'),
    'top': ('top', 'query', 'int', 'How many of the biggest and of the least used, 1 to 100; '
            'without it, 10.'),
    'addedBy': ('by', 'query', 'str', 'What makes a row, one or more with commas: job, jobid, '
                'user, system, library, device, volume, day; without it, job.'),
    'mountsSince': ('since', 'query', 'str', 'Only the mounts that ended from then on (ISO 8601, '
                    'UTC; a date is its first moment).'),
    'mountsUntil': ('until', 'query', 'str', 'Only the mounts that ended up to then (a date is its '
                    'last moment: the whole day is in).'),
    'ofEvent': ('event', 'query', 'str', 'Only this event.'),
    'ofSystem': ('system', 'query', 'str', 'Only what is of this z/OS system.'),
    'by': ('operator', 'query', 'str', 'Only what this user, or name, asked for.'),
    'ofMethod': ('method', 'query', 'str', 'Only these: POST, PATCH, DELETE, GET (a download) or '
                 'CLI (a tool of the server).'),
    'ofStatus': ('status', 'query', 'int', 'Only what was answered so.'),
    'refused': ('refused', 'query', '<true,false>', 'true: only what was refused or failed (400 or '
                'more); false: only what was not.'),
    'order': ('order', 'query', '<newest,oldest>', 'Which are the first; without it, the newest.'),
    'cursor': ('cursor', 'query', 'str', 'The "next" of the page before, with the same filters: go '
               'on from there.'),
    'format': ('format', 'query', '<csv,jsonl>', "Without it, CSV.  There, a ' is before what a "
               'spreadsheet would take for a formula, at the beginning of a text or after a '
               'separator in it.'),
    'separator': ('separator', 'query', '<comma,semicolon>', 'Of a CSV; without it, commas.'),
    'operator': ('X-ETAPE-Operator', 'header', 'str',
                 'Who asks, for the journal: 1 to 32 letters, digits, spaces and . _ @ -.  Only '
                 'with the single token, which has no name; a replacement in a library that '
                 'DFSMSrmm manages, a rollback, a restore and "overwritten_returns" need it.'),
    'background': ('X-ETAPE-Background', 'header', 'str',
                   '1: nobody is looking, and the session is not kept alive.'),
}

ERRORS = {
    400: ('BadRequest', 'Error', 'The request is not one that is taken.'),
    401: ('Unauthorized', 'Error', 'The credential is missing, wrong or ended.'),
    403: ('Forbidden', 'Refused', 'It is known who asks, and it may not.'),
    404: ('NotFound', 'Error', 'There is no such thing.'),
    409: ('Conflict', 'Error', 'Not as things are now; "error" says why.'),
    413: ('TooLarge', 'Error', 'The body is longer than 64 KiB.'),
    423: ('Locked', 'LockedError', 'Too many failed logins of this user: later.'),
    429: ('TooMany', 'Error', 'Too often, or too many at once: later.'),
    500: ('Failed', 'Error', 'It failed: "error" and the log of the server say what.'),
    503: ('Unavailable', 'Error', 'Not now: the server is stopping, a folder does not answer, or '
          'a library is not in service.'),
}
RETRY = (423, 429)              # with Retry-After
# The answers that are not JSON, by the first name of their route.
MEDIA = {'metrics': ('text/plain; version=0.0.4; charset=utf-8',),
         'export': tuple(FORMATS.values()),
         '/export/usage': ('text/csv; charset=utf-8',)}
SAID = {200: 'Done.', 201: 'Made.', 202: 'Accepted: it is done later.', 409: 'Refused.',
        503: 'Not now.'}
# What opens a route, when it is not the key or the session of who has the permission.
SCHEMES = {'GET /metrics': ('key', 'session', 'metrics'), 'POST /me/keys': ('session',),
           'POST /ha/drain': ('key',), 'POST /ha/release': ('key',)}
SECURITY = {
    'key': 'The API key of a user, or the single token of a server without users.',
    'session': 'What POST /login gives.',
    'metrics': 'The token of the metrics.',
}
ABOUT = ('The management API of the ETAPE virtual tape server.\n\nTimes are ISO 8601, in UTC with '
         'Z.  An object may have keys that are not here, and a text whose values are listed '
         '(x-extensible-enum) may have another one: a client has to take both.  '
         'x-etape-permission is the one that a user needs; "self": any user; "none": no '
         'credential.')

_PLAIN = {'str': {'type': 'string'}, 'int': {'type': 'integer'}, 'num': {'type': 'number'},
          'bool': {'type': 'boolean'}, 'null': {'type': 'null'}, 'any': {},
          'true': {'type': 'boolean', 'const': True}}


def _reference(group, name):
    return {'$ref': f'#/components/{group}/{name}'}


def _split(text):
    """'A|[B|C]' -> ['A', '[B|C]']."""
    parts, depth = [''], 0
    for char in text:
        depth += (char in '[{') - (char in ']}')
        if char == '|' and not depth:
            parts.append('')
        else:
            parts[-1] += char
    return parts


def _type(text):
    """The JSON Schema of a type."""
    parts = _split(text)
    if len(parts) > 1:
        made = [_type(part) for part in parts]
        if any('$ref' in one for one in made):
            return {'oneOf': made}
        whole = {key: value for one in made for key, value in one.items()}
        whole['type'] = [one['type'] for one in made]
        if 'enum' in whole:
            whole['enum'] = [*whole['enum'], None]
        return whole
    inside = text[1:-1]
    if text[0] == '[':
        return {'type': 'array', 'items': _type(inside)}
    if text[0] == '{':
        return {'type': 'object', 'additionalProperties': _type(inside)}
    if text[0] in '(<':
        return {'type': 'string',
                'enum' if text[0] == '<' else 'x-extensible-enum': inside.split(',')}
    return dict(_PLAIN[text]) if text in _PLAIN else _reference('schemas', text)


def _fields(name):
    """{key: (its type, whether it may be absent, its text)} of a shape."""
    found = {}
    for word in SCHEMAS[name].split():
        if word[0] == '+':
            found.update(_fields(word[1:]))
        else:
            key, _, kind = word.partition(':')
            found[key.rstrip('?')] = [kind, key[-1] == '?', None]
    for names, text in TEXTS.items():
        shape, _, keys = names.partition('.')
        if shape == name:
            for key in keys.split():
                found[key][2] = text
    return found


def _schema(name):
    said = {'description': TEXTS[name]} if name in TEXTS else {}
    if ':' not in SCHEMAS[name]:
        return said | _type(SCHEMAS[name])
    fields = _fields(name)
    said |= {'type': 'object', 'properties': {
        key: _type(kind) | ({'description': text} if text else {})
        for key, (kind, _, text) in fields.items()}}
    required = [key for key, (_, may, _) in fields.items() if not may]
    return said | ({'required': required} if required else {})


def _errors(method, path, permission, row):
    """The statuses of a route that are not its own answers: those of every
    route like it, and those of its row."""
    also = {500, 503, *map(int, row.errors.split())}
    if permission != OPEN:
        also.add(401)
    if permission not in (OPEN, SELF):
        also.add(403)
        if method != 'GET':
            also.add(400)                               # X-ETAPE-Operator
    if method in ('POST', 'PATCH'):
        also |= {400, 413}
    if '{' in path:
        also.add(404)
    return also - set(row.answers)


def _answer(text, kind, *media):
    return {'description': text, 'content': {one: {'schema': _type(kind)}
                                             for one in media or ('application/json',)}}


def _parameter(name, where, kind, text):
    return {'name': name, 'in': where, 'required': where == 'path', 'description': text,
            'schema': _type(kind)}


def _operation(method, path, permission):
    row = OPERATIONS[f'{method} {path}']
    schemes = SCHEMES.get(f'{method} {path}', ('key', 'session'))
    said = {'operationId': row.name, 'summary': row.text, 'x-etape-permission': permission,
            'security': [] if permission == OPEN else [{scheme: []} for scheme in schemes]}
    names = [part[1:-1] for part in path.split('/') if part[:1] == '{']
    names += row.query.split()
    if permission != OPEN and method == 'GET':
        names.append('background')
    elif permission not in (OPEN, SELF):
        names.append('operator')
    if names:
        said['parameters'] = [_reference('parameters', name) for name in names]
    if row.body:
        said['requestBody'] = {'required': row.body[-1] != '?', 'content': {
            'application/json': {'schema': _type(row.body.rstrip('?'))}}}
    media = MEDIA.get(path) or MEDIA.get(path.split('/')[1], ('application/json',))
    answers = {status: _answer(SAID[status], kind, *media) for status, kind in row.answers.items()}
    answers |= {status: _reference('responses', ERRORS[status][0])
                for status in _errors(method, path, permission, row)}
    said['responses'] = {str(status): answers[status] for status in sorted(answers)}
    return said


def _path(pattern):
    """'/libraries/{library}' of ('libraries', '*'): the names of PARAMETERS
    are in OPERATIONS."""
    return next((path for path in (key.partition(' ')[2] for key in OPERATIONS)
                 if len(path.split('/')) == len(pattern) + 1 and all(
                     part == got or part[0] == '{' and got == '*'
                     for part, got in zip(path.split('/')[1:], pattern))), None)


@functools.cache
def document(routes, version):
    """The document (a dict) of these ROUTES, made once.  Nobody changes it."""
    rows = [(*key.split(' '), OPEN) for key in UNLISTED]
    rows += [(method, _path(pattern), permission) for method, pattern, permission in routes]
    paths = {}
    for method, path, permission in rows:
        paths.setdefault('/api/v1' + path, {})[method.lower()] = _operation(
            method, path, permission)
    responses = {}
    for status, (name, kind, text) in ERRORS.items():
        responses[name] = _answer(text, kind)
        if status in RETRY:
            responses[name]['headers'] = {'Retry-After': {
                'description': 'Seconds.', 'schema': {'type': 'integer'}}}
    return {'openapi': '3.1.0',
            'info': {'title': 'ETAPE management API', 'version': version, 'description': ABOUT},
            'servers': [{'url': '/'}],
            'paths': paths,
            'components': {
                'schemas': {name: _schema(name) for name in SCHEMAS},
                'responses': responses,
                'parameters': {name: _parameter(*said) for name, said in PARAMETERS.items()},
                'securitySchemes': {name: {'type': 'http', 'scheme': 'bearer', 'description': text}
                                    for name, text in SECURITY.items()}}}

BEGIN TRANSACTION;
CREATE TABLE attachment (
    type text,
    id text,
    filename text,
    size integer,
    time integer,
    description text,
    author text,
    UNIQUE (type,id,filename)
);
INSERT INTO "attachment" VALUES('wiki','Notes','notes.txt',11,1705060800000000,'Notes','alice');
INSERT INTO "attachment" VALUES('ticket','3','screenshot.png',66,1704542400000000,'A screenshot','admin');
INSERT INTO "attachment" VALUES('milestone','milestone1','plan.txt',9,1705147200000000,'','joe');
CREATE TABLE auth_cookie (
    cookie text,
    name text,
    ipnr text,
    time integer,
    UNIQUE (cookie,ipnr,name)
);
INSERT INTO "auth_cookie" VALUES('0123456789abcdef0123456789abcdef','joe','127.0.0.1',1704110400);
CREATE TABLE cache (
    id integer PRIMARY KEY,
    generation integer,
    key text
);
INSERT INTO "cache" VALUES(472382151,1,'trac.ticket.model.MilestoneCache.milestones');
INSERT INTO "cache" VALUES(660951007,1,'trac.ticket.api.TicketSystem.fields');
INSERT INTO "cache" VALUES(901198563,177,'trac.wiki.api.WikiSystem.pages');
INSERT INTO "cache" VALUES(1722364385,4,'trac.perm.DefaultPermissionStore._all_permissions');
INSERT INTO "cache" VALUES(2085311731,1,'trac.wiki.interwiki.InterWikiMap.interwiki_map');
CREATE TABLE component (
    name text PRIMARY KEY,
    owner text,
    description text
);
INSERT INTO "component" VALUES('component1','somebody',NULL);
INSERT INTO "component" VALUES('component2','somebody',NULL);
CREATE TABLE enum (
    type text,
    name text,
    value text,
    description text,
    UNIQUE (type,name)
);
INSERT INTO "enum" VALUES('resolution','fixed','1',NULL);
INSERT INTO "enum" VALUES('resolution','invalid','2',NULL);
INSERT INTO "enum" VALUES('resolution','wontfix','3',NULL);
INSERT INTO "enum" VALUES('resolution','duplicate','4',NULL);
INSERT INTO "enum" VALUES('resolution','worksforme','5',NULL);
INSERT INTO "enum" VALUES('priority','blocker','1',NULL);
INSERT INTO "enum" VALUES('priority','critical','2',NULL);
INSERT INTO "enum" VALUES('priority','major','3',NULL);
INSERT INTO "enum" VALUES('priority','minor','4',NULL);
INSERT INTO "enum" VALUES('priority','trivial','5',NULL);
INSERT INTO "enum" VALUES('ticket_type','defect','1',NULL);
INSERT INTO "enum" VALUES('ticket_type','enhancement','2',NULL);
INSERT INTO "enum" VALUES('ticket_type','task','3',NULL);
CREATE TABLE milestone (
    name text PRIMARY KEY,
    due integer,
    completed integer,
    description text
);
INSERT INTO "milestone" VALUES('milestone1',1706184000000000,0,'The first milestone');
INSERT INTO "milestone" VALUES('milestone2',0,1705233600000000,'');
INSERT INTO "milestone" VALUES('milestone3',0,0,NULL);
INSERT INTO "milestone" VALUES('milestone4',0,0,NULL);
CREATE TABLE node_change (
    id integer PRIMARY KEY,
    repos integer,
    rev text,
    path text,
    node_type text,
    change_type text,
    base_path text,
    base_rev text
);
INSERT INTO "node_change" VALUES(1,1,'4f2c8e1d00000000000000000000000000000000','README','F','A',NULL,NULL);
INSERT INTO "node_change" VALUES(2,1,'4f2c8e1d00000000000000000000000000000000','src','D','A',NULL,NULL);
INSERT INTO "node_change" VALUES(3,1,'9a7b3c5e00000000000000000000000000000000','README','F','E','README','4f2c8e1d00000000000000000000000000000000');
CREATE TABLE notify_subscription (
    id integer PRIMARY KEY,
    time integer,
    changetime integer,
    class text,
    sid text,
    authenticated integer,
    distributor text,
    format text,
    priority integer,
    adverb text
);
INSERT INTO "notify_subscription" VALUES(1,1705492800000000,1705492800000000,'TicketOwnerSubscriber','joe',1,'email','text/plain',1,'always');
INSERT INTO "notify_subscription" VALUES(2,1705492800000000,1705492800000000,'TicketReporterSubscriber','joe',1,'email','text/html',2,'never');
INSERT INTO "notify_subscription" VALUES(3,1705492800000000,1705492800000000,'CarbonCopySubscriber','8d5e6b0f1c2a3e4d5f6a7b8c',0,'email','text/plain',1,'always');
CREATE TABLE notify_watch (
    id integer PRIMARY KEY,
    sid text,
    authenticated integer,
    class text,
    realm text,
    target text
);
INSERT INTO "notify_watch" VALUES(1,'joe',1,'WatchSubscriber','ticket','1');
INSERT INTO "notify_watch" VALUES(2,'8d5e6b0f1c2a3e4d5f6a7b8c',0,'WatchSubscriber','wiki','Notes');
CREATE TABLE permission (
    username text,
    action text,
    UNIQUE (username,action)
);
INSERT INTO "permission" VALUES('anonymous','LOG_VIEW');
INSERT INTO "permission" VALUES('anonymous','FILE_VIEW');
INSERT INTO "permission" VALUES('anonymous','WIKI_VIEW');
INSERT INTO "permission" VALUES('authenticated','WIKI_CREATE');
INSERT INTO "permission" VALUES('authenticated','WIKI_MODIFY');
INSERT INTO "permission" VALUES('anonymous','SEARCH_VIEW');
INSERT INTO "permission" VALUES('anonymous','REPORT_VIEW');
INSERT INTO "permission" VALUES('anonymous','REPORT_SQL_VIEW');
INSERT INTO "permission" VALUES('anonymous','TICKET_VIEW');
INSERT INTO "permission" VALUES('authenticated','TICKET_CREATE');
INSERT INTO "permission" VALUES('authenticated','TICKET_MODIFY');
INSERT INTO "permission" VALUES('anonymous','BROWSER_VIEW');
INSERT INTO "permission" VALUES('anonymous','TIMELINE_VIEW');
INSERT INTO "permission" VALUES('anonymous','CHANGESET_VIEW');
INSERT INTO "permission" VALUES('anonymous','ROADMAP_VIEW');
INSERT INTO "permission" VALUES('anonymous','MILESTONE_VIEW');
INSERT INTO "permission" VALUES('developer','TICKET_MODIFY');
INSERT INTO "permission" VALUES('developer','WIKI_ADMIN');
INSERT INTO "permission" VALUES('joe','developer');
INSERT INTO "permission" VALUES('admin','TRAC_ADMIN');
INSERT INTO "permission" VALUES('alice','REPORT_ADMIN');
CREATE TABLE report (
    id integer PRIMARY KEY,
    author text,
    title text,
    query text,
    description text
);
INSERT INTO "report" VALUES(1,NULL,'Active Tickets','SELECT p.value AS __color__,
   t.id AS ticket, t.summary, t.component, t.version, t.milestone,
   t.type AS type, t.owner, t.status, t.time AS created,
   t.changetime AS _changetime, t.description AS _description,
   t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = ''priority''
  WHERE t.status <> ''closed''
  ORDER BY CAST(p.value AS integer), t.milestone, t.type, t.time
',' * List all active tickets by priority.
 * Color each row based on priority.
');
INSERT INTO "report" VALUES(3,NULL,'Active Tickets by Milestone','SELECT p.value AS __color__,
   ''Milestone ''||t.milestone AS __group__,
   t.id AS ticket, t.summary, t.component, t.version, t.type AS type,
   t.owner, t.status, t.time AS created, t.changetime AS _changetime,
   t.description AS _description, t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = ''priority''
  WHERE t.status <> ''closed''
  ORDER BY (t.milestone IS NULL), t.milestone, CAST(p.value AS integer), t.type, t.time
','This report shows how to color results by priority,
while grouping results by milestone.

Last modification time, description and reporter are included as hidden fields
for useful RSS export.
');
INSERT INTO "report" VALUES(4,NULL,'Accepted, Active Tickets by Owner','SELECT p.value AS __color__,
   t.owner AS __group__,
   t.id AS ticket, t.summary, t.component, t.milestone, t.type AS type,
   t.time AS created, t.changetime AS _changetime,
   t.description AS _description, t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = ''priority''
  WHERE t.status = ''accepted''
  ORDER BY t.owner, CAST(p.value AS integer), t.type, t.time
','List accepted tickets, group by ticket owner, sorted by priority.
');
INSERT INTO "report" VALUES(5,NULL,'Accepted, Active Tickets by Owner (Full Description)','SELECT p.value AS __color__,
   t.owner AS __group__,
   t.id AS ticket, t.summary, t.component, t.milestone, t.type AS type,
   t.time AS created, t.description AS _description_,
   t.changetime AS _changetime, t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = ''priority''
  WHERE t.status = ''accepted''
  ORDER BY t.owner, CAST(p.value AS integer), t.type, t.time
','List tickets accepted, group by ticket owner.
This report demonstrates the use of full-row display.
');
INSERT INTO "report" VALUES(6,NULL,'All Tickets By Milestone  (Including closed)','SELECT p.value AS __color__,
   t.milestone AS __group__,
   (CASE t.status
      WHEN ''closed'' THEN ''color: #777; background: #ddd; border-color: #ccc;''
      ELSE
        (CASE t.owner WHEN $USER THEN ''font-weight: bold'' END)
    END) AS __style__,
   t.id AS ticket, t.summary, t.component, t.status, t.resolution, t.version,
   t.type AS type, t.priority, t.owner, t.changetime AS modified,
   t.time AS _time, t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = ''priority''
  ORDER BY (t.milestone IS NULL), t.milestone DESC, (t.status = ''closed''),
        (CASE t.status WHEN ''closed'' THEN t.changetime ELSE (-1) * CAST(p.value AS integer) END) DESC
','A more complex example to show how to make advanced reports.
');
INSERT INTO "report" VALUES(7,NULL,'My Tickets','SELECT p.value AS __color__,
       (CASE
         WHEN t.owner = $USER AND t.status = ''accepted'' THEN ''Accepted''
         WHEN t.owner = $USER THEN ''Owned''
         WHEN t.reporter = $USER THEN ''Reported''
         ELSE ''Commented'' END) AS __group__,
       t.id AS ticket, t.summary, t.component, t.version, t.milestone,
       t.type AS type, t.priority, t.time AS created,
       t.changetime AS _changetime, t.description AS _description,
       t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = ''priority''
  WHERE t.status <> ''closed'' AND
        (t.owner = $USER OR t.reporter = $USER OR
         EXISTS (SELECT * FROM ticket_change tc
                 WHERE tc.ticket = t.id AND tc.author = $USER AND
                       tc.field = ''comment''))
  ORDER BY (COALESCE(t.owner, '''') = $USER AND t.status = ''accepted'') DESC,
           COALESCE(t.owner, '''') = $USER DESC,
           COALESCE(t.reporter, '''') = $USER DESC,
           CAST(p.value AS integer), t.milestone, t.type, t.time
','This report demonstrates the use of the automatically set
USER dynamic variable, replaced with the username of the
logged in user when executed.
');
INSERT INTO "report" VALUES(8,NULL,'Active Tickets, Mine first','SELECT p.value AS __color__,
   (CASE t.owner
     WHEN $USER THEN ''My Tickets''
     ELSE ''Active Tickets''
    END) AS __group__,
   t.id AS ticket, t.summary, t.component, t.version, t.milestone,
   t.type AS type, t.owner, t.status, t.time AS created,
   t.changetime AS _changetime, t.description AS _description,
   t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = ''priority''
  WHERE t.status <> ''closed''
  ORDER BY (COALESCE(t.owner, '''') = $USER) DESC, CAST(p.value AS integer), t.milestone, t.type, t.time
',' * List all active tickets by priority.
 * Show all tickets owned by the logged in user in a group first.
');
INSERT INTO "report" VALUES(9,'joe','My open tickets','SELECT id AS ticket, summary FROM ticket WHERE owner=$USER AND status<>''closed''','Tickets I own');
CREATE TABLE repository (
    id integer,
    name text,
    value text,
    UNIQUE (id,name)
);
INSERT INTO "repository" VALUES(1,'name','myrepo');
INSERT INTO "repository" VALUES(1,'dir','/var/lib/git/myrepo.git');
INSERT INTO "repository" VALUES(1,'type','git');
INSERT INTO "repository" VALUES(1,'description','My repository');
INSERT INTO "repository" VALUES(1,'repository_dir','/var/lib/git/myrepo.git');
INSERT INTO "repository" VALUES(1,'youngest_rev','9a7b3c5e00000000000000000000000000000000');
INSERT INTO "repository" VALUES(2,'name','main');
INSERT INTO "repository" VALUES(2,'dir',NULL);
INSERT INTO "repository" VALUES(2,'alias','myrepo');
CREATE TABLE revision (
    repos integer,
    rev text,
    time integer,
    author text,
    message text,
    UNIQUE (repos,rev)
);
INSERT INTO "revision" VALUES(1,'4f2c8e1d00000000000000000000000000000000',1705320000000000,'joe <joe@example.org>','Initial import');
INSERT INTO "revision" VALUES(1,'9a7b3c5e00000000000000000000000000000000',1705406400000000,'alice','Fix #1');
CREATE TABLE session (
    sid text,
    authenticated integer,
    last_visit integer,
    UNIQUE (sid,authenticated)
);
INSERT INTO "session" VALUES('joe',1,1704110400);
INSERT INTO "session" VALUES('alice',1,1704196800);
INSERT INTO "session" VALUES('admin',1,1704283200);
INSERT INTO "session" VALUES('carol',1,1704369600);
INSERT INTO "session" VALUES('erin',1,1704456000);
INSERT INTO "session" VALUES('Bob Smith',1,0);
INSERT INTO "session" VALUES('8d5e6b0f1c2a3e4d5f6a7b8c',0,1704110400);
INSERT INTO "session" VALUES('1a2b3c4d5e6f7a8b9c0d1e2f',0,1704196800);
CREATE TABLE session_attribute (
    sid text,
    authenticated integer,
    name text,
    value text,
    UNIQUE (sid,authenticated,name)
);
INSERT INTO "session_attribute" VALUES('joe',1,'name','Joe Bloggs');
INSERT INTO "session_attribute" VALUES('joe',1,'email','joe@example.org');
INSERT INTO "session_attribute" VALUES('joe',1,'tz','Europe/Paris');
INSERT INTO "session_attribute" VALUES('joe',1,'language','fr');
INSERT INTO "session_attribute" VALUES('joe',1,'wiki_editor_height','30');
INSERT INTO "session_attribute" VALUES('alice',1,'name','Alice Liddell');
INSERT INTO "session_attribute" VALUES('alice',1,'email','alice@example.org');
INSERT INTO "session_attribute" VALUES('alice',1,'dateinfo','absolute');
INSERT INTO "session_attribute" VALUES('alice',1,'query_href','/query?status=!closed&owner=alice');
INSERT INTO "session_attribute" VALUES('carol',1,'password','$apr1$Pt4q9Jw2$2WVPk59rEyCTb3G5D5ZiY/');
INSERT INTO "session_attribute" VALUES('carol',1,'email','carol@example.org');
INSERT INTO "session_attribute" VALUES('8d5e6b0f1c2a3e4d5f6a7b8c',0,'name','Anonymous');
INSERT INTO "session_attribute" VALUES('8d5e6b0f1c2a3e4d5f6a7b8c',0,'email','anon@example.org');
INSERT INTO "session_attribute" VALUES('1a2b3c4d5e6f7a8b9c0d1e2f',0,'tz','UTC');
CREATE TABLE system (
    name text PRIMARY KEY,
    value text
);
INSERT INTO "system" VALUES('initial_database_version','45');
INSERT INTO "system" VALUES('database_version','45');
INSERT INTO "system" VALUES('tags_version','1');
CREATE TABLE tags (tagspace text, name text, tag text);
INSERT INTO "tags" VALUES('wiki','Notes','documentation');
CREATE TABLE ticket (
    id integer PRIMARY KEY,
    type text,
    time integer,
    changetime integer,
    component text,
    severity text,
    priority text,
    owner text,
    reporter text,
    cc text,
    version text,
    milestone text,
    status text,
    resolution text,
    summary text,
    description text,
    keywords text
);
INSERT INTO "ticket" VALUES(1,'defect',1704110400123456,1704196800654321,'component1',NULL,'major','alice','joe',NULL,'1.0','milestone1','new',NULL,'First ticket','Line one
Line two','');
INSERT INTO "ticket" VALUES(3,'defect',1704283200000000,1704542400000000,'component2',NULL,'major','admin','admin',NULL,NULL,NULL,'closed','fixed','Third ticket',NULL,NULL);
CREATE TABLE ticket_change (
    ticket integer,
    time integer,
    author text,
    field text,
    oldvalue text,
    newvalue text,
    UNIQUE (ticket,time,field)
);
INSERT INTO "ticket_change" VALUES(1,1704196800654321,'alice','owner','joe','alice');
INSERT INTO "ticket_change" VALUES(1,1704196800654321,'alice','comment','1','Looks good.');
INSERT INTO "ticket_change" VALUES(3,1704369600000000,'admin','status','new','accepted');
INSERT INTO "ticket_change" VALUES(3,1704369600000000,'admin','owner','< default >','admin');
INSERT INTO "ticket_change" VALUES(3,1704369600000000,'admin','comment','1','Taking it, at last.');
INSERT INTO "ticket_change" VALUES(3,1704456000000000,'admin','status','accepted','closed');
INSERT INTO "ticket_change" VALUES(3,1704456000000000,'admin','resolution',NULL,'fixed');
INSERT INTO "ticket_change" VALUES(3,1704456000000000,'admin','comment','2','Done.');
INSERT INTO "ticket_change" VALUES(3,1704369600000000,'admin','_comment0','Taking it.','1704542400000000');
INSERT INTO "ticket_change" VALUES(99,1704628800000000,'admin','comment','1','On a deleted ticket');
CREATE TABLE ticket_custom (
    ticket integer,
    name text,
    value text,
    UNIQUE (ticket,name)
);
INSERT INTO "ticket_custom" VALUES(1,'due_date','001705752000000000');
INSERT INTO "ticket_custom" VALUES(1,'estimate','3');
INSERT INTO "ticket_custom" VALUES(1,'reviewed','1');
INSERT INTO "ticket_custom" VALUES(3,'reviewed','0');
INSERT INTO "ticket_custom" VALUES(99,'estimate','5');
CREATE TABLE version (
    name text PRIMARY KEY,
    time integer,
    description text
);
INSERT INTO "version" VALUES('1.0',0,NULL);
INSERT INTO "version" VALUES('2.0',0,NULL);
CREATE TABLE wiki (
    name text,
    version integer,
    time integer,
    author text,
    text text,
    comment text,
    readonly integer,
    UNIQUE (name,version)
);
INSERT INTO "wiki" VALUES('SandBox',1,1795764332347394,'trac','= The Sandbox =

This is just a page to practice and learn WikiFormatting. 

Go ahead, edit it freely.
',NULL,0);
INSERT INTO "wiki" VALUES('WikiStart',1,1795764332349866,'trac','= Welcome to Trac

Trac is a ''''''minimalistic'''''' approach to ''''''web-based'''''' management of
''''''software projects''''''. Its goal is to simplify effective tracking and
handling of software issues, enhancements and overall progress.

All aspects of Trac have been designed with the single goal to
''''''help developers write great software'''''' while ''''''staying out of the way''''''
and imposing as little as possible on a team''s established process and
culture.

As all Wiki pages, this page is editable, this means that you can
modify the contents of this page simply by using your
web-browser. Simply click on the "Edit this page" link at the bottom
of the page. WikiFormatting will give you a detailed description of
available Wiki formatting commands.

"[wiki:TracAdmin trac-admin] ''''yourenvdir'''' initenv" created
a new Trac environment, containing a default set of wiki pages and some sample
data. This newly created environment also contains
[wiki:TracGuide documentation] to help you get started with your project.

You can use [wiki:TracAdmin trac-admin] to configure
[http://trac.edgewall.org/ Trac] to better fit your project, especially in
regard to ''''components'''', ''''versions'''' and ''''milestones''''.


TracGuide is a good place to start.

Enjoy! [[BR]]
''''The Trac Team''''

== Starting Points

 * TracGuide --  Built-in Documentation
 * [http://trac.edgewall.org/ The Trac project] -- Trac Open Source Project
 * [http://trac.edgewall.org/wiki/TracFaq Trac FAQ] -- Frequently Asked Questions
 * TracSupport --  Trac Support

For a complete list of local wiki pages, see TitleIndex.
',NULL,0);
INSERT INTO "wiki" VALUES('WikiStart',2,1704715200000000,'joe','= Welcome =

See the [wiki:Notes notes].
','Our own start page',0);
INSERT INTO "wiki" VALUES('Notes',1,1704801600000000,'alice','First version.
','',0);
INSERT INTO "wiki" VALUES('Notes',2,1704888000000000,'joe','Second version.
','Second',0);
INSERT INTO "wiki" VALUES('Notes',3,1704974400000000,'alice','Third version: Ünïcödé.
',NULL,0);
INSERT INTO "wiki" VALUES('Notes/Sub',1,1705060800000000,'joe','A sub-page.
','',0);
INSERT INTO "wiki" VALUES('ReadOnlyPage',1,1705147200000000,'admin','Nobody edits this page.
','Locked',1);
CREATE INDEX session_last_visit_idx ON session (last_visit);
CREATE INDEX session_authenticated_idx ON session (authenticated);
CREATE INDEX wiki_time_idx ON wiki (time);
CREATE INDEX revision_repos_time_idx ON revision (repos,time);
CREATE INDEX node_change_repos_rev_path_idx ON node_change (repos,rev,path);
CREATE INDEX node_change_repos_path_rev_idx ON node_change (repos,path,rev);
CREATE INDEX ticket_time_idx ON ticket (time);
CREATE INDEX ticket_status_idx ON ticket (status);
CREATE INDEX ticket_change_ticket_idx ON ticket_change (ticket);
CREATE INDEX ticket_change_time_idx ON ticket_change (time);
CREATE INDEX notify_subscription_sid_authenticated_idx ON notify_subscription (sid,authenticated);
CREATE INDEX notify_subscription_class_idx ON notify_subscription (class);
CREATE INDEX notify_watch_sid_authenticated_class_idx ON notify_watch (sid,authenticated,class);
CREATE INDEX notify_watch_class_realm_target_idx ON notify_watch (class,realm,target);
COMMIT;

-- A database made by the first version of the app (schema 1: text ids such as 'ayesha').
-- Built with that version's own code; used by test_upgrade.py.  The accounts in it are test data.
CREATE TABLE audit_log (
	id INTEGER NOT NULL, 
	workspace_id INTEGER, 
	profile_id VARCHAR(32) NOT NULL, 
	at DATETIME NOT NULL, 
	action VARCHAR(40) NOT NULL, 
	detail VARCHAR(300) NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "audit_log" VALUES(1,3,'u_7e7235dddf7d78df','2026-12-01 09:40:32.000000','account.create','Account and budget created');
INSERT INTO "audit_log" VALUES(2,3,'u_7e7235dddf7d78df','2026-12-01 09:40:32.000000','transaction.add','Added Mega Mart -Rs 2,500');
INSERT INTO "audit_log" VALUES(3,3,'u_7e7235dddf7d78df','2026-12-01 09:40:32.000000','transaction.add','Added Mega Mart refund +Rs 500');
INSERT INTO "audit_log" VALUES(4,3,'u_7e7235dddf7d78df','2026-12-01 09:40:32.000000','import.upload','Uploaded bank.csv (2 rows) for review');
INSERT INTO "audit_log" VALUES(5,3,'u_7e7235dddf7d78df','2026-12-01 09:40:32.000000','import.commit','Imported 2 transactions from bank.csv (0 rows skipped)');
INSERT INTO "audit_log" VALUES(6,4,'u_038228d3aee8e92f','2026-12-01 09:40:32.000000','account.create','Account and budget created');
INSERT INTO "audit_log" VALUES(7,4,'u_038228d3aee8e92f','2026-12-01 09:40:32.000000','transaction.add','Added Chai Corner -Rs 700');
INSERT INTO "audit_log" VALUES(8,4,'u_038228d3aee8e92f','2026-12-01 09:40:33.000000','account.delete','Account deleted by its owner (data kept)');
INSERT INTO "audit_log" VALUES(9,3,'u_7e7235dddf7d78df','2026-12-01 09:40:33.000000','import.upload','Uploaded bank.csv (1 rows) for review');
INSERT INTO "audit_log" VALUES(10,3,'u_7e7235dddf7d78df','2026-12-01 09:40:33.000000','import.commit','Imported 1 transactions from bank.csv (0 rows skipped)');
INSERT INTO "audit_log" VALUES(11,3,'u_7e7235dddf7d78df','2026-12-01 09:40:33.000000','import.undo','Full undo of bank.csv: removed 1');
INSERT INTO "audit_log" VALUES(12,2,'coach_sara','2026-12-01 09:40:33.000000','note.add','Coach note on budget:groceries');
CREATE TABLE budgets (
	id INTEGER NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	category_id VARCHAR(32) NOT NULL, 
	monthly_limit BIGINT NOT NULL, 
	version INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_budget_ws_cat UNIQUE (workspace_id, category_id), 
	CONSTRAINT ck_budget_limit CHECK (monthly_limit > 0), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE, 
	FOREIGN KEY(category_id) REFERENCES categories (id)
);
INSERT INTO "budgets" VALUES(1,1,'dining',700000,1);
INSERT INTO "budgets" VALUES(2,1,'groceries',400000,1);
INSERT INTO "budgets" VALUES(3,1,'transport',450000,1);
INSERT INTO "budgets" VALUES(4,1,'shopping',300000,1);
INSERT INTO "budgets" VALUES(5,1,'education',250000,1);
INSERT INTO "budgets" VALUES(6,1,'health',150000,1);
INSERT INTO "budgets" VALUES(7,2,'groceries',5000000,1);
INSERT INTO "budgets" VALUES(8,2,'dining',1500000,1);
INSERT INTO "budgets" VALUES(9,2,'transport',2500000,1);
INSERT INTO "budgets" VALUES(10,2,'utilities',2000000,1);
INSERT INTO "budgets" VALUES(11,2,'shopping',1200000,1);
INSERT INTO "budgets" VALUES(12,2,'health',500000,1);
CREATE TABLE categories (
	id VARCHAR(32) NOT NULL, 
	name VARCHAR(60) NOT NULL, 
	grp VARCHAR(16) NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "categories" VALUES('salary','Salary','income');
INSERT INTO "categories" VALUES('allowance','Allowance','income');
INSERT INTO "categories" VALUES('other_income','Other income','income');
INSERT INTO "categories" VALUES('housing','Rent & housing','expense');
INSERT INTO "categories" VALUES('utilities','Utilities','expense');
INSERT INTO "categories" VALUES('phone_internet','Phone & internet','expense');
INSERT INTO "categories" VALUES('groceries','Groceries','expense');
INSERT INTO "categories" VALUES('dining','Food & dining','expense');
INSERT INTO "categories" VALUES('transport','Transport & fuel','expense');
INSERT INTO "categories" VALUES('education','Education','expense');
INSERT INTO "categories" VALUES('health','Health','expense');
INSERT INTO "categories" VALUES('shopping','Shopping','expense');
INSERT INTO "categories" VALUES('subscriptions','Subscriptions & fitness','expense');
INSERT INTO "categories" VALUES('giving','Gifts & charity','expense');
INSERT INTO "categories" VALUES('savings_transfer','Transfer to savings','transfer');
INSERT INTO "categories" VALUES('uncategorised','Uncategorised','expense');
CREATE TABLE coach_notes (
	id INTEGER NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	coach_id VARCHAR(32) NOT NULL, 
	target VARCHAR(40) NOT NULL, 
	text VARCHAR(600) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE, 
	FOREIGN KEY(coach_id) REFERENCES profiles (id)
);
INSERT INTO "coach_notes" VALUES(1,2,'coach_sara','budget:groceries','Groceries are close to the limit most months. A weekly cap of about Rs 11,500 may help.','2026-12-01 09:40:32.000000');
INSERT INTO "coach_notes" VALUES(2,2,'coach_sara','budget:groceries','Weekly cap?','2026-12-01 09:40:33.000000');
CREATE TABLE deleted_accounts (
	profile_id VARCHAR(32) NOT NULL, 
	workspace_id INTEGER, 
	name VARCHAR(80) NOT NULL, 
	email VARCHAR(254), 
	deleted_at DATETIME NOT NULL, 
	PRIMARY KEY (profile_id), 
	FOREIGN KEY(profile_id) REFERENCES profiles (id) ON DELETE CASCADE, 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE
);
INSERT INTO "deleted_accounts" VALUES('u_038228d3aee8e92f',4,'Gone User','gone@example.com','2026-12-01 09:40:33.000000');
CREATE TABLE goal_contributions (
	id INTEGER NOT NULL, 
	goal_id INTEGER NOT NULL, 
	on_date DATE NOT NULL, 
	amount BIGINT NOT NULL, 
	note VARCHAR(200) NOT NULL, 
	transfer_txn_id INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(goal_id) REFERENCES goals (id) ON DELETE CASCADE
);
INSERT INTO "goal_contributions" VALUES(1,1,'2026-05-01',1000000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(2,1,'2026-06-01',600000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(3,1,'2026-07-01',600000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(4,1,'2026-08-01',600000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(5,1,'2026-09-01',600000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(6,2,'2026-05-01',800000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(7,2,'2026-06-01',100000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(8,2,'2026-07-01',100000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(9,2,'2026-08-01',100000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(10,2,'2026-09-01',100000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(11,3,'2026-05-01',12000000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(12,3,'2026-06-01',1500000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(13,3,'2026-07-01',1500000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(14,3,'2026-08-01',1500000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(15,3,'2026-09-01',1500000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(16,3,'2026-10-01',1500000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(17,3,'2026-11-01',1500000,'Seed contribution',NULL);
INSERT INTO "goal_contributions" VALUES(18,4,'2026-05-01',30000000,'Seed contribution',NULL);
CREATE TABLE goals (
	id INTEGER NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	target BIGINT NOT NULL, 
	deadline DATE NOT NULL, 
	monthly_plan BIGINT NOT NULL, 
	created_on DATE NOT NULL, 
	version INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE
);
INSERT INTO "goals" VALUES(1,1,'New laptop',12000000,'2027-07-15',600000,'2026-05-01',1);
INSERT INTO "goals" VALUES(2,1,'Emergency fund',2000000,'2027-09-15',100000,'2026-05-01',1);
INSERT INTO "goals" VALUES(3,2,'Car down payment',60000000,'2028-05-15',1500000,'2026-05-01',1);
INSERT INTO "goals" VALUES(4,2,'Emergency fund (3 months)',45000000,'2028-11-15',500000,'2026-05-01',1);
CREATE TABLE import_batches (
	id INTEGER NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	profile_id VARCHAR(32) NOT NULL, 
	file_name VARCHAR(200) NOT NULL, 
	imported_at DATETIME NOT NULL, 
	row_count INTEGER NOT NULL, 
	skipped_count INTEGER NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	undone_at DATETIME, 
	summary_json TEXT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE
);
INSERT INTO "import_batches" VALUES(1,3,'u_7e7235dddf7d78df','bank.csv','2026-12-01 09:40:32.000000',2,0,'committed',NULL,'{"imported": 2, "skipped": 0, "skipped_rows": [], "refunds": 0, "kept_duplicates": 0, "sign": "positive_is_out", "date_order": null}');
INSERT INTO "import_batches" VALUES(2,3,'u_7e7235dddf7d78df','bank.csv','2026-12-01 09:40:33.000000',1,0,'undone','2026-12-01 09:40:33.000000','{"imported": 1, "skipped": 0, "skipped_rows": [], "refunds": 0, "kept_duplicates": 0, "sign": "positive_is_out", "date_order": null}');
CREATE TABLE import_drafts (
	id INTEGER NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	profile_id VARCHAR(32) NOT NULL, 
	file_name VARCHAR(200) NOT NULL, 
	content TEXT NOT NULL, 
	settings_json TEXT NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE
);
CREATE TABLE import_journal (
	id INTEGER NOT NULL, 
	batch_id INTEGER NOT NULL, 
	table_name VARCHAR(32) NOT NULL, 
	record_id INTEGER NOT NULL, 
	op VARCHAR(8) NOT NULL, 
	before_json TEXT, 
	after_version INTEGER, 
	at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(batch_id) REFERENCES import_batches (id) ON DELETE CASCADE
);
INSERT INTO "import_journal" VALUES(1,1,'transactions',657,'insert',NULL,1,'2026-12-01 09:40:32.000000');
INSERT INTO "import_journal" VALUES(2,1,'transactions',658,'insert',NULL,1,'2026-12-01 09:40:32.000000');
INSERT INTO "import_journal" VALUES(3,2,'transactions',660,'insert',NULL,1,'2026-12-01 09:40:33.000000');
INSERT INTO "import_journal" VALUES(4,2,'transactions',660,'delete','{"id": 660, "workspace_id": 3, "posted_on": "2026-11-13", "amount": -120000, "payee": "Pharma Plus", "description": "Pharma Plus", "category_id": "health", "category_source": "rule", "kind": "normal", "recurring_id": null, "occurrence_date": null, "refund_of": null, "import_batch_id": 2, "raw_row": "{\"row\": 2, \"values\": [\"2026-11-13\", \"Pharma Plus\", \"1200\"]}", "source_mapping": "{\"columns\": {\"date\": \"Date\", \"description\": \"Description\", \"amount\": \"Amount\"}, \"sign\": \"positive_is_out\", \"date_order\": null}", "note": "", "created_by": "u_7e7235dddf7d78df", "created_at": "2026-12-01 09:40:33", "updated_at": "2026-12-01 09:40:33", "version": 1}',1,'2026-12-01 09:40:33.000000');
CREATE TABLE memberships (
	profile_id VARCHAR(32) NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	permission VARCHAR(8) NOT NULL, 
	PRIMARY KEY (profile_id, workspace_id), 
	FOREIGN KEY(profile_id) REFERENCES profiles (id) ON DELETE CASCADE, 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE
);
INSERT INTO "memberships" VALUES('ayesha',1,'edit');
INSERT INTO "memberships" VALUES('bilal',2,'edit');
INSERT INTO "memberships" VALUES('sana',2,'edit');
INSERT INTO "memberships" VALUES('u_7e7235dddf7d78df',3,'edit');
INSERT INTO "memberships" VALUES('u_038228d3aee8e92f',4,'edit');
CREATE TABLE meta (
	"key" VARCHAR(40) NOT NULL, 
	value TEXT NOT NULL, 
	PRIMARY KEY ("key")
);
INSERT INTO "meta" VALUES('seeded','2026-11-15');
INSERT INTO "meta" VALUES('simulate_storage_failure','0');
CREATE TABLE preferences (
	profile_id VARCHAR(32) NOT NULL, 
	lens VARCHAR(10) NOT NULL, 
	theme VARCHAR(10) NOT NULL, 
	reduced_motion VARCHAR(6) NOT NULL, 
	horizon INTEGER NOT NULL, 
	PRIMARY KEY (profile_id), 
	FOREIGN KEY(profile_id) REFERENCES profiles (id) ON DELETE CASCADE
);
INSERT INTO "preferences" VALUES('u_7e7235dddf7d78df','summary','dark','system',60);
CREATE TABLE profiles (
	id VARCHAR(32) NOT NULL, 
	display_name VARCHAR(80) NOT NULL, 
	role VARCHAR(16) NOT NULL, 
	blurb VARCHAR(200) NOT NULL, 
	email VARCHAR(254), 
	password_hash VARCHAR(255), 
	is_demo BOOLEAN NOT NULL, 
	created_at DATETIME, 
	is_deleted BOOLEAN DEFAULT 0 NOT NULL, 
	deleted_at DATETIME, 
	deleted_email VARCHAR(254), 
	PRIMARY KEY (id), 
	CONSTRAINT ck_profile_role CHECK (role IN ('owner','manager','coach')), 
	UNIQUE (email)
);
INSERT INTO "profiles" VALUES('ayesha','Ayesha','owner','University student managing her own allowance (personal budget).',NULL,NULL,1,NULL,0,NULL,NULL);
INSERT INTO "profiles" VALUES('bilal','Bilal Khan','manager','Manages the Khan household budget and bills.',NULL,NULL,1,NULL,0,NULL,NULL);
INSERT INTO "profiles" VALUES('sana','Sana Khan','manager','Second editor of the Khan household budget.',NULL,NULL,1,NULL,0,NULL,NULL);
INSERT INTO "profiles" VALUES('coach_sara','Coach Sara','coach','Financial coach. Read-only access to budgets that are shared with her.',NULL,NULL,1,NULL,0,NULL,NULL);
INSERT INTO "profiles" VALUES('u_7e7235dddf7d78df','Zara Ahmed','owner','','zara@example.com','scrypt:32768:8:1$Hwq4Wi9dWrBrClJZ$08b1287d08585e41f5873edf0ae2ead341b336f27c6b725d62cd2e76980aa6e2a664e4a00898ec73b9f269c2528ed66f75904ba2a089e033df6575198f34bb89',0,'2026-12-01 09:40:32.000000',0,NULL,NULL);
INSERT INTO "profiles" VALUES('u_038228d3aee8e92f','Gone User','owner','',NULL,'scrypt:32768:8:1$G0cTxqMZ39aOZO42$eb8caa19c03b9b4904b190848cda67a588f9a026e12d967193d8c0b3e17dfdd7a1463fda15d79c88f42616dc402a857c0dff58f9a3d7025dd3f040f1c801c1c5',0,'2026-12-01 09:40:32.000000',1,'2026-12-01 09:40:33.000000','gone@example.com');
CREATE TABLE recurring_bills (
	id INTEGER NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	payee VARCHAR(80) NOT NULL, 
	category_id VARCHAR(32) NOT NULL, 
	amount BIGINT NOT NULL, 
	cadence VARCHAR(10) NOT NULL, 
	anchor_date DATE NOT NULL, 
	tolerance_pct INTEGER NOT NULL, 
	end_date DATE, 
	active BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	version INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_bill_amount CHECK (amount <> 0), 
	CONSTRAINT ck_bill_cadence CHECK (cadence IN ('weekly','monthly','quarterly','yearly')), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE, 
	FOREIGN KEY(category_id) REFERENCES categories (id)
);
INSERT INTO "recurring_bills" VALUES(1,1,'Monthly allowance','Family Transfer','allowance',2800000,'monthly','2026-05-01',0,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(2,1,'Hostel rent','Iqbal Hall Hostel','housing',-1200000,'monthly','2026-05-03',0,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(3,1,'Mobile bundle','Zing Mobile','phone_internet',-120000,'monthly','2026-05-10',5,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(4,2,'Salary','Indus Textiles Payroll','salary',19500000,'monthly','2026-05-01',0,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(5,2,'House rent','Landlord Rashid','housing',-5500000,'monthly','2026-05-05',0,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(6,2,'Electricity','Metro Power Co.','utilities',-1200000,'monthly','2026-05-20',50,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(7,2,'Gas','GasLine Utility','utilities',-300000,'monthly','2026-05-18',60,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(8,2,'Internet','NetZone Broadband','phone_internet',-350000,'monthly','2026-05-12',0,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(9,2,'Mobile packages','Zing Mobile','phone_internet',-240000,'monthly','2026-05-10',5,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(10,2,'School fees','Bright Future School','education',-2800000,'quarterly','2026-05-08',0,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(11,2,'Gym','FitZone Gym','subscriptions',-400000,'monthly','2026-05-07',0,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(12,2,'StreamFlix','StreamFlix','subscriptions',-65000,'monthly','2026-05-15',0,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(13,2,'Savings transfer','Savings Account','savings_transfer',-1500000,'monthly','2026-05-02',0,NULL,1,'2026-12-01 09:40:32.000000',1);
INSERT INTO "recurring_bills" VALUES(14,2,'Monthly donation','Hope Foundation','giving',-200000,'monthly','2026-05-25',0,NULL,1,'2026-12-01 09:40:32.000000',1);
CREATE TABLE rules (
	id INTEGER NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	pattern VARCHAR(80) NOT NULL, 
	category_id VARCHAR(32) NOT NULL, 
	priority INTEGER NOT NULL, 
	source VARCHAR(8) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE, 
	FOREIGN KEY(category_id) REFERENCES categories (id)
);
INSERT INTO "rules" VALUES(1,1,'payroll','salary',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(36,2,'payroll','salary',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(71,3,'payroll','salary',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(72,3,'salary','salary',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(73,3,'family transfer','allowance',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(74,3,'allowance','allowance',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(75,3,'tutoring','other_income',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(76,3,'freelance','other_income',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(77,3,'hostel','housing',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(78,3,'landlord','housing',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(79,3,'house rent','housing',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(80,3,'power co','utilities',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(81,3,'gasline','utilities',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(82,3,'water board','utilities',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(83,3,'netzone','phone_internet',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(84,3,'zing mobile','phone_internet',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(85,3,'mega mart','groceries',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(86,3,'al noor grocers','groceries',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(87,3,'sabzi','groceries',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(88,3,'cafeteria','dining',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(89,3,'quickbite','dining',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(90,3,'karahi house','dining',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(91,3,'chai corner','dining',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(92,3,'ridenow','transport',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(93,3,'metro card','transport',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(94,3,'petroone','transport',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(95,3,'book bazaar','education',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(96,3,'print shop','education',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(97,3,'bright future school','education',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(98,3,'pharma plus','health',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(99,3,'city clinic','health',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(100,3,'bazaar online','shopping',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(101,3,'style hub','shopping',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(102,3,'streamflix','subscriptions',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(103,3,'fitzone','subscriptions',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(104,3,'hope foundation','giving',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(105,3,'savings account','savings_transfer',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(106,4,'payroll','salary',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(107,4,'salary','salary',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(108,4,'family transfer','allowance',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(109,4,'allowance','allowance',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(110,4,'tutoring','other_income',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(111,4,'freelance','other_income',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(112,4,'hostel','housing',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(113,4,'landlord','housing',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(114,4,'house rent','housing',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(115,4,'power co','utilities',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(116,4,'gasline','utilities',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(117,4,'water board','utilities',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(118,4,'netzone','phone_internet',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(119,4,'zing mobile','phone_internet',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(120,4,'mega mart','groceries',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(121,4,'al noor grocers','groceries',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(122,4,'sabzi','groceries',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(123,4,'cafeteria','dining',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(124,4,'quickbite','dining',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(125,4,'karahi house','dining',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(126,4,'chai corner','dining',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(127,4,'ridenow','transport',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(128,4,'metro card','transport',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(129,4,'petroone','transport',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(130,4,'book bazaar','education',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(131,4,'print shop','education',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(132,4,'bright future school','education',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(133,4,'pharma plus','health',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(134,4,'city clinic','health',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(135,4,'bazaar online','shopping',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(136,4,'style hub','shopping',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(137,4,'streamflix','subscriptions',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(138,4,'fitzone','subscriptions',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(139,4,'hope foundation','giving',0,'system','2026-12-01 09:40:32.000000');
INSERT INTO "rules" VALUES(140,4,'savings account','savings_transfer',0,'system','2026-12-01 09:40:32.000000');
CREATE TABLE scenarios (
	id INTEGER NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	adjustments_json TEXT NOT NULL, 
	created_by VARCHAR(32) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE
);
INSERT INTO "scenarios" VALUES(1,2,'Cancel gym, eat out 30% less','[{"kind": "cancel_bill", "bill_id": 11}, {"kind": "scale_category", "category_id": "dining", "percent": -30}]','bilal','2026-12-01 09:40:32.000000');
CREATE TABLE sharing_grants (
	id INTEGER NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	coach_id VARCHAR(32) NOT NULL, 
	scope VARCHAR(8) NOT NULL, 
	granted_by VARCHAR(32) NOT NULL, 
	granted_at DATETIME NOT NULL, 
	revoked_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE, 
	FOREIGN KEY(coach_id) REFERENCES profiles (id), 
	FOREIGN KEY(granted_by) REFERENCES profiles (id)
);
INSERT INTO "sharing_grants" VALUES(1,2,'coach_sara','summary','bilal','2026-12-01 09:40:32.000000',NULL);
CREATE TABLE transactions (
	id INTEGER NOT NULL, 
	workspace_id INTEGER NOT NULL, 
	posted_on DATE NOT NULL, 
	amount BIGINT NOT NULL, 
	payee VARCHAR(80) NOT NULL, 
	description VARCHAR(160) NOT NULL, 
	category_id VARCHAR(32) NOT NULL, 
	category_source VARCHAR(8) NOT NULL, 
	kind VARCHAR(10) NOT NULL, 
	recurring_id INTEGER, 
	occurrence_date DATE, 
	refund_of INTEGER, 
	import_batch_id INTEGER, 
	raw_row TEXT, 
	source_mapping TEXT, 
	note VARCHAR(600) NOT NULL, 
	created_by VARCHAR(32) NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	version INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_txn_amount CHECK (amount <> 0), 
	CONSTRAINT ck_txn_kind CHECK (kind IN ('normal','refund','transfer')), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE, 
	FOREIGN KEY(category_id) REFERENCES categories (id), 
	FOREIGN KEY(recurring_id) REFERENCES recurring_bills (id) ON DELETE SET NULL
);
INSERT INTO "transactions" VALUES(1,1,'2026-05-01',2800000,'Family Transfer','Monthly allowance','allowance','rule','normal',1,'2026-05-01',NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(2,1,'2026-05-01',-53000,'Book Bazaar Cafe','Book Bazaar Cafe - coffee and snacks','education','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(3,1,'2026-05-01',-15000,'Campus Print Shop','Print shop - assignments','education','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(4,1,'2026-05-02',-31000,'Campus Cafeteria','Campus Cafeteria lunch','dining','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(5,1,'2026-05-02',-30000,'RideNow','RideNow trip','transport','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(6,1,'2026-05-03',-20000,'RideNow','RideNow trip','transport','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(7,1,'2026-05-04',-31000,'RideNow','RideNow trip','transport','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(8,1,'2026-05-04',-150000,'Al-Noor Grocers','Al-Noor Grocers','groceries','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(9,1,'2026-05-05',-1200000,'Iqbal Hall Hostel','Hostel rent','housing','rule','normal',2,'2026-05-03',NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(10,1,'2026-05-05',-18000,'Campus Cafeteria','Campus Cafeteria lunch','dining','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(11,1,'2026-05-05',-110000,'QuickBite Delivery','QuickBite Delivery order','dining','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(12,1,'2026-05-05',-21000,'RideNow','RideNow trip','transport','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(13,1,'2026-05-06',340000,'Home Tutoring','Tutoring - O-level maths','other_income','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(14,1,'2026-05-08',-24000,'RideNow','RideNow trip','transport','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(15,1,'2026-05-09',-39000,'Book Bazaar Cafe','Book Bazaar Cafe - coffee and snacks','education','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(317,2,'2026-05-01',-945000,'Mega Mart','Mega Mart weekly shop','groceries','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(318,2,'2026-05-02',-1500000,'Savings Account','Savings transfer','savings_transfer','rule','transfer',13,'2026-05-02',NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(319,2,'2026-05-02',-160000,'QuickBite Delivery','QuickBite Delivery order','dining','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(320,2,'2026-05-02',3335000,'Freelance Design Client','Freelance design payment','other_income','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(321,2,'2026-05-03',19500000,'Indus Textiles Payroll','Salary','salary','rule','normal',4,'2026-05-01',NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(322,2,'2026-05-03',-195000,'Sabzi Mandi','Sabzi Mandi vegetables','groceries','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(323,2,'2026-05-04',-85000,'Al-Noor Grocers','Al-Noor Grocers','groceries','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(324,2,'2026-05-04',-150000,'Sabzi Mandi','Sabzi Mandi vegetables','groceries','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(325,2,'2026-05-04',-510000,'PetroOne','PetroOne fuel','transport','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(326,2,'2026-05-05',-5500000,'Landlord Rashid','House rent','housing','rule','normal',5,'2026-05-05',NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(327,2,'2026-05-05',-160000,'Al-Noor Grocers','Al-Noor Grocers','groceries','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(328,2,'2026-05-08',-2800000,'Bright Future School','School fees','education','rule','normal',10,'2026-05-08',NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(329,2,'2026-05-08',-400000,'FitZone Gym','Gym','subscriptions','rule','normal',11,'2026-05-07',NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(330,2,'2026-05-09',-185000,'Sabzi Mandi','Sabzi Mandi vegetables','groceries','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(331,2,'2026-05-09',-165000,'QuickBite Delivery','QuickBite Delivery order','dining','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','seed','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(655,3,'2026-11-10',-250000,'Mega Mart','Mega Mart','groceries','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','u_7e7235dddf7d78df','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(656,3,'2026-11-10',50000,'Mega Mart refund','Mega Mart refund','groceries','rule','refund',NULL,NULL,NULL,NULL,NULL,NULL,'','u_7e7235dddf7d78df','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(657,3,'2026-11-11',-90000,'QuickBite','QuickBite','dining','rule','normal',NULL,NULL,NULL,1,'{"row": 2, "values": ["2026-11-11", "QuickBite", "900"]}','{"columns": {"date": "Date", "description": "Description", "amount": "Amount"}, "sign": "positive_is_out", "date_order": null}','','u_7e7235dddf7d78df','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(658,3,'2026-11-12',-30000,'RideNow','RideNow','transport','rule','normal',NULL,NULL,NULL,1,'{"row": 3, "values": ["2026-11-12", "RideNow", "300"]}','{"columns": {"date": "Date", "description": "Description", "amount": "Amount"}, "sign": "positive_is_out", "date_order": null}','','u_7e7235dddf7d78df','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
INSERT INTO "transactions" VALUES(659,4,'2026-11-10',-70000,'Chai Corner','Chai Corner','dining','rule','normal',NULL,NULL,NULL,NULL,NULL,NULL,'','u_038228d3aee8e92f','2026-12-01 09:40:32.000000','2026-12-01 09:40:32.000000',1);
CREATE TABLE workspaces (
	id INTEGER NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	currency VARCHAR(3) NOT NULL, 
	opening_balance BIGINT NOT NULL, 
	opening_date DATE NOT NULL, 
	is_demo BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	is_deleted BOOLEAN DEFAULT 0 NOT NULL, 
	deleted_at DATETIME, 
	PRIMARY KEY (id)
);
INSERT INTO "workspaces" VALUES(1,'Ayesha’s student budget','personal','PKR',800000,'2026-05-01',1,'2026-12-01 09:40:32.000000',0,NULL);
INSERT INTO "workspaces" VALUES(2,'Khan household','household','PKR',15000000,'2026-05-01',1,'2026-12-01 09:40:32.000000',0,NULL);
INSERT INTO "workspaces" VALUES(3,'Zara’s budget','personal','PKR',0,'2026-11-15',0,'2026-12-01 09:40:32.000000',0,NULL);
INSERT INTO "workspaces" VALUES(4,'Gone’s budget','personal','PKR',0,'2026-11-15',0,'2026-12-01 09:40:32.000000',1,'2026-12-01 09:40:33.000000');
CREATE INDEX ix_txn_ws_date ON transactions (workspace_id, posted_on);
CREATE INDEX ix_txn_batch ON transactions (import_batch_id);

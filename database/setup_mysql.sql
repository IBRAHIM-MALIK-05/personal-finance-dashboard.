-- Run once in MySQL Workbench as root. Replace CHANGE_ME with a password (twice) and put the
-- same password in backend/.env. The app creates its tables itself on first run.

CREATE DATABASE IF NOT EXISTS hci_project_local      CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE USER IF NOT EXISTS 'hci_project_local_app'@'localhost' IDENTIFIED BY 'CHANGE_ME';
ALTER USER 'hci_project_local_app'@'localhost' IDENTIFIED BY 'CHANGE_ME';
GRANT ALL PRIVILEGES ON hci_project_local.*      TO 'hci_project_local_app'@'localhost';
FLUSH PRIVILEGES;

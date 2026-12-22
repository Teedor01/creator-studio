-- Schema of the original single-owner studio (generated from the uploaded code, before multi-user)
CREATE TABLE app_settings (
	"key" VARCHAR(80) NOT NULL, 
	value JSON NOT NULL, 
	PRIMARY KEY ("key")
);
CREATE TABLE generations (
	id VARCHAR(32) NOT NULL, 
	client_request_id VARCHAR(64), 
	kind VARCHAR(10) NOT NULL, 
	mode VARCHAR(20) NOT NULL, 
	prompt TEXT NOT NULL, 
	negative_prompt TEXT, 
	model VARCHAR(255) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	phase VARCHAR(32), 
	crynux_task_id VARCHAR(128), 
	params JSON NOT NULL, 
	submitted JSON, 
	raw_status JSON, 
	error_code VARCHAR(40), 
	error_message TEXT, 
	error_info JSON, 
	source_generation_id VARCHAR(32), 
	prompt_id VARCHAR(32), 
	media_count INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	submitted_at DATETIME, 
	completed_at DATETIME, 
	last_polled_at DATETIME, 
	PRIMARY KEY (id), 
	UNIQUE (client_request_id)
);
CREATE INDEX ix_generations_created_at ON generations (created_at);
CREATE INDEX ix_generations_crynux_task_id ON generations (crynux_task_id);
CREATE INDEX ix_generations_kind ON generations (kind);
CREATE INDEX ix_generations_status ON generations (status);
CREATE TABLE prompts (
	id VARCHAR(32) NOT NULL, 
	title VARCHAR(200) NOT NULL, 
	category VARCHAR(80) NOT NULL, 
	kind VARCHAR(10) NOT NULL, 
	text TEXT NOT NULL, 
	negative_text TEXT, 
	notes TEXT, 
	is_example INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_prompts_category ON prompts (category);
CREATE TABLE uploads (
	id VARCHAR(32) NOT NULL, 
	kind VARCHAR(10) NOT NULL, 
	filename VARCHAR(255) NOT NULL, 
	rel_path VARCHAR(500) NOT NULL, 
	mime VARCHAR(60) NOT NULL, 
	size_bytes INTEGER NOT NULL, 
	width INTEGER, 
	height INTEGER, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE experiments (
	generation_id VARCHAR(32) NOT NULL, 
	hypothesis TEXT NOT NULL, 
	observations TEXT NOT NULL, 
	worked TEXT NOT NULL, 
	failed TEXT NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (generation_id), 
	FOREIGN KEY(generation_id) REFERENCES generations (id) ON DELETE CASCADE
);
CREATE TABLE media (
	id VARCHAR(32) NOT NULL, 
	generation_id VARCHAR(32) NOT NULL, 
	idx INTEGER NOT NULL, 
	rel_path VARCHAR(500) NOT NULL, 
	mime VARCHAR(60) NOT NULL, 
	size_bytes INTEGER NOT NULL, 
	width INTEGER, 
	height INTEGER, 
	duration FLOAT, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (generation_id, idx), 
	FOREIGN KEY(generation_id) REFERENCES generations (id) ON DELETE CASCADE
);
CREATE INDEX ix_media_generation_id ON media (generation_id);

CREATE TABLE exercice (
    exercice_id UUID NOT NULL,
    statement VARCHAR NOT NULL,
    solution VARCHAR NOT NULL,
    generated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    hints VARCHAR,
    PRIMARY KEY (exercice_id)
);

CREATE TABLE notion (
    notion_id UUID NOT NULL,
    referentiel_key VARCHAR(100) NOT NULL,
    title VARCHAR(100) NOT NULL,
    description VARCHAR NOT NULL,
    PRIMARY KEY (notion_id),
    UNIQUE (referentiel_key)
);

CREATE TABLE user_ (
    sso_id UUID NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    last_active TIMESTAMP WITHOUT TIME ZONE,
    role VARCHAR(50) NOT NULL,
    email VARCHAR(100) NOT NULL,
    name VARCHAR(100) NOT NULL,
    PRIMARY KEY (sso_id),
    UNIQUE (email)
);

CREATE TABLE competence (
    competence_id UUID NOT NULL,
    referentiel_code VARCHAR(50) NOT NULL,
    title VARCHAR NOT NULL,
    level VARCHAR(50) NOT NULL,
    notion_id UUID NOT NULL,
    PRIMARY KEY (competence_id),
    UNIQUE (referentiel_code),
    FOREIGN KEY(notion_id) REFERENCES notion (notion_id)
);

CREATE TABLE conversation (
    conversation_id UUID NOT NULL,
    context_type VARCHAR(50) NOT NULL,
    status VARCHAR(50) NOT NULL,
    started_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    title VARCHAR(100) NOT NULL,
    notion_id UUID,
    sso_id UUID NOT NULL,
    PRIMARY KEY (conversation_id),
    FOREIGN KEY(notion_id) REFERENCES notion (notion_id),
    FOREIGN KEY(sso_id) REFERENCES user_ (sso_id)
);

CREATE TABLE module_recommendation (
    recommendation_id UUID NOT NULL,
    sso_id UUID NOT NULL,
    notion_source_id UUID NOT NULL,
    notion_lacunaire_id UUID NOT NULL,
    notion_lacunaire_nom VARCHAR(200) NOT NULL,
    count INTEGER NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (recommendation_id),
    CONSTRAINT module_recommendation_user_source_lacunaire_unique UNIQUE (sso_id, notion_source_id, notion_lacunaire_id),
    FOREIGN KEY(sso_id) REFERENCES user_ (sso_id),
    FOREIGN KEY(notion_source_id) REFERENCES notion (notion_id),
    FOREIGN KEY(notion_lacunaire_id) REFERENCES notion (notion_id)
);

CREATE TABLE notion_progress (
    progress_id UUID NOT NULL,
    sso_id UUID NOT NULL,
    notion_id UUID NOT NULL,
    training_started BOOLEAN NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (progress_id),
    CONSTRAINT notion_progress_user_notion_unique UNIQUE (sso_id, notion_id),
    FOREIGN KEY(sso_id) REFERENCES user_ (sso_id),
    FOREIGN KEY(notion_id) REFERENCES notion (notion_id)
);

CREATE TABLE session_history (
    session_history_id UUID NOT NULL,
    sso_id UUID NOT NULL,
    notion_id UUID NOT NULL,
    session_type VARCHAR(50) NOT NULL,
    score NUMERIC(5, 2) NOT NULL,
    correct_count INTEGER NOT NULL,
    total_count INTEGER NOT NULL,
    qcm_correct INTEGER NOT NULL,
    qcm_total INTEGER NOT NULL,
    qro_correct INTEGER NOT NULL,
    qro_total INTEGER NOT NULL,
    sbs_correct INTEGER NOT NULL,
    sbs_total INTEGER NOT NULL,
    started_at TIMESTAMP WITHOUT TIME ZONE,
    ended_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (session_history_id),
    FOREIGN KEY(sso_id) REFERENCES user_ (sso_id),
    FOREIGN KEY(notion_id) REFERENCES notion (notion_id)
);

CREATE INDEX idx_session_history_user_notion_ended ON session_history (sso_id, notion_id, ended_at);

CREATE TABLE generer (
    competence_id UUID NOT NULL,
    exercice_id UUID NOT NULL,
    PRIMARY KEY (competence_id, exercice_id),
    FOREIGN KEY(competence_id) REFERENCES competence (competence_id),
    FOREIGN KEY(exercice_id) REFERENCES exercice (exercice_id)
);

CREATE TABLE message (
    message_id UUID NOT NULL,
    role VARCHAR(50) NOT NULL,
    content VARCHAR NOT NULL,
    sent_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    conversation_id UUID NOT NULL,
    PRIMARY KEY (message_id),
    FOREIGN KEY(conversation_id) REFERENCES conversation (conversation_id)
);

CREATE TABLE progression (
    progression_id UUID NOT NULL,
    score NUMERIC(3, 2) NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE,
    level VARCHAR(50) NOT NULL,
    attempts_count INTEGER NOT NULL,
    competence_id UUID NOT NULL,
    sso_id UUID NOT NULL,
    PRIMARY KEY (progression_id),
    CONSTRAINT progression_user_competence_unique UNIQUE (sso_id, competence_id),
    FOREIGN KEY(competence_id) REFERENCES competence (competence_id),
    FOREIGN KEY(sso_id) REFERENCES user_ (sso_id)
);

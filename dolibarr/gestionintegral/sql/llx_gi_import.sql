CREATE TABLE llx_gi_import (
    entity integer NOT NULL,
    demande varchar(50) NOT NULL,
    nature varchar(12) NOT NULL,
    document_id integer NOT NULL DEFAULT 0,
    PRIMARY KEY (entity, demande, nature)
) ENGINE=innodb;

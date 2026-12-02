-- 기준 데이터 (DB TRD 11-06 v0.1)

INSERT INTO job_families (code, name) VALUES
 ('BE','백엔드'), ('AI','AI'), ('FE','프론트엔드'), ('EMB','임베디드'), ('DATA','데이터');

-- 기술 사전: 계정주 제공 목록(11-06) 그대로. 사전 밖 기술은 skill_id null로 남기고 보고한다.
INSERT INTO skills (name, category, subcategory, is_coding_lang) VALUES
 ('Python','language','backend',true), ('Java','language','backend',true),
 ('Go','language','backend',false), ('C++','language','backend',false), ('C#','language','backend',false),
 ('Rust','language','backend',false), ('Kotlin','language','backend',false), ('PHP','language','backend',false),
 ('JavaScript','language','frontend',false), ('TypeScript','language','frontend',false),
 ('HTML5','language','frontend',false), ('CSS3','language','frontend',false),
 ('R','language','data',false), ('SQL','language','data',false), ('MATLAB','language','data',false),
 ('Scala','language','data',false), ('SAS','language','data',false),
 ('C','language','system',false), ('Assembly','language','system',false);

INSERT INTO skills (name, category, subcategory)
SELECT n, 'data_messaging', sc FROM (VALUES
 ('Kafka','messaging'),('RabbitMQ','messaging'),('Apache Pulsar','messaging'),('Amazon SQS','messaging'),('MQTT','messaging'),
 ('Spark','bigdata'),('Hadoop','bigdata'),('Flink','bigdata'),('Hive','bigdata'),('Presto','bigdata'),('Trino','bigdata'),
 ('Airflow','pipeline'),('Luigi','pipeline'),('Prefect','pipeline'),('Dagster','pipeline')) v(n, sc);

INSERT INTO skills (name, category, subcategory)
SELECT n, 'framework', sc FROM (VALUES
 ('Spring Boot','backend'),('Django','backend'),('FastAPI','backend'),('Flask','backend'),('Node.js','backend'),
 ('Express','backend'),('NestJS','backend'),('ASP.NET','backend'),
 ('React','frontend'),('Vue.js','frontend'),('Angular','frontend'),('Svelte','frontend'),('Next.js','frontend'),
 ('PyTorch','ai'),('TensorFlow','ai'),('Keras','ai'),('Scikit-Learn','ai'),('Hugging Face','ai'),
 ('LangChain','ai'),('LlamaIndex','ai'),('OpenCV','ai'),
 ('Pandas','analysis'),('NumPy','analysis'),('SciPy','analysis')) v(n, sc);

INSERT INTO skills (name, category, subcategory)
SELECT n, 'database', sc FROM (VALUES
 ('MySQL','rdb'),('PostgreSQL','rdb'),('Oracle','rdb'),('MSSQL','rdb'),('MariaDB','rdb'),
 ('Redis','nosql'),('MongoDB','nosql'),('Cassandra','nosql'),('DynamoDB','nosql'),('HBase','nosql'),('Couchbase','nosql'),
 ('Elasticsearch','search_dw'),('OpenSearch','search_dw'),('BigQuery','search_dw'),('Snowflake','search_dw'),('Redshift','search_dw'),
 ('Pinecone','vector'),('Milvus','vector'),('Qdrant','vector'),('Chroma','vector'),('FAISS','vector'),('pgvector','vector')) v(n, sc);

INSERT INTO skills (name, category, subcategory)
SELECT n, 'devops', sc FROM (VALUES
 ('Docker','container'),('Kubernetes','container'),('Podman','container'),('OpenShift','container'),
 ('Jenkins','cicd'),('GitHub Actions','cicd'),('GitLab CI','cicd'),('ArgoCD','cicd'),('CircleCI','cicd'),
 ('Terraform','iac'),('Ansible','iac'),('CloudFormation','iac'),
 ('AWS','cloud'),('GCP','cloud'),('Azure','cloud'),('Ncloud','cloud'),
 ('Prometheus','monitoring'),('Grafana','monitoring'),('ELK Stack','monitoring'),('Datadog','monitoring'),('New Relic','monitoring'),
 ('Git','vcs'),('GitHub','vcs'),('GitLab','vcs'),('Bitbucket','vcs'),('VS Code','ide'),('IntelliJ','ide')) v(n, sc);

INSERT INTO skills (name, category, subcategory)
SELECT n, 'design_pm', sc FROM (VALUES
 ('Figma','design'),('Adobe XD','design'),('Sketch','design'),('Zeplin','design'),('Photoshop','design'),('Illustrator','design'),
 ('Jira','pm'),('Confluence','pm'),('Notion','pm'),('Slack','pm'),('Trello','pm'),('Miro','pm')) v(n, sc);

-- 별칭: 이름 소문자 + 흔한 표기
INSERT INTO skill_aliases (alias, skill_id) SELECT lower(name), skill_id FROM skills;
INSERT INTO skill_aliases (alias, skill_id)
SELECT a, (SELECT skill_id FROM skills WHERE name = n) FROM (VALUES
 ('golang','Go'), ('html','HTML5'), ('css','CSS3'), ('js','JavaScript'), ('ts','TypeScript'),
 ('k8s','Kubernetes'), ('sql server','MSSQL'), ('google cloud platform','GCP'), ('microsoft azure','Azure'),
 ('nodejs','Node.js'), ('vue','Vue.js'), ('sklearn','Scikit-Learn'), ('scikit learn','Scikit-Learn'),
 ('huggingface','Hugging Face'), ('postgres','PostgreSQL'), ('vscode','VS Code'), ('spring','Spring Boot'),
 ('docker compose','Docker'), ('elk','ELK Stack'), ('sqs','Amazon SQS'), ('pulsar','Apache Pulsar')) v(a, n);

-- 보유기술 분야 매핑: v0.3 PDF 3명에서 나온 분야명. 처음 보는 분야는 적재 때 '미매핑'으로 보고됨
INSERT INTO skill_field_map (field_raw, field_std) VALUES
 ('백엔드 개발','백엔드 개발'), ('프론트엔드 개발','프론트엔드 개발'), ('데이터베이스','데이터베이스'),
 ('설계 및 구현','설계 및 구현'), ('트래픽 처리','트래픽 처리'), ('예외 처리','예외 처리'),
 ('테스트','테스트'), ('개발환경','개발환경'), ('API 활용','API 활용'), ('협업','협업'),
 ('화면 구현','프론트엔드 개발'), ('데이터 저장','데이터베이스'), ('외부 연동','API 활용'),
 ('프로그래밍','기타'), ('데이터 처리','기타'), ('개발 관련','기타');

-- 검색 짝 (계정주 설계 + 11-06 결정)
INSERT INTO retrieval_pairs
 (query_kind, source_fields, target_doc_type, target_index_type, target_tiers, method, fusion_group, top_k, phase, status) VALUES
 ('project_vs_project', '{project}',            'project',    'tech',    '{3}', 'hybrid', NULL, 3, 'screening', 'confirmed'),
 ('tech_vs_incident',   '{tech_experience}',    'incident',   'tech',    '{3}', 'hybrid', NULL, 3, 'screening', 'confirmed'),
 ('tech_vs_hr',         '{tech_experience}',    'hr_request', 'tech',    '{3}', 'hybrid', 'hr', 3, 'screening', 'confirmed'),
 ('motivation_vs_hr',   '{motivation}',         'hr_request', 'nontech', '{3}', 'hybrid', 'hr', 3, 'screening', 'confirmed'),
 ('career_vs_hr',       '{career_duty}',        'hr_request', 'tech',    '{3}', 'hybrid', NULL, 3, 'screening', 'proposed'),
 ('hyde_talent',        '{aspiration,personality}', 'talent', 'nontech', '{4}', 'hyde',   NULL, 3, 'post_pass', 'confirmed');

-- 공고: 이력서 v0.2 요약에 수준이 적힌 2개만. JP-AI-01·JP-FE-01은 수준·언어 확인 후 추가
INSERT INTO job_postings (posting_code, job_family, title, career_level, min_relevant_months, required_langs) VALUES
 ('JP-BE-01', 'BE', '백엔드 플랫폼', '경력', 24, '{python,java}'),
 ('JP-BE-02', 'BE', '서비스 개발',   '신입',  0, '{python,java}');

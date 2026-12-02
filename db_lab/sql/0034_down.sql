-- 0034 되돌리기. 계정·세션·문의·동의 기록이나 지원서 수정 기록이 있으면 지우지 않고 멈춘다.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM applicant_accounts) OR EXISTS (SELECT 1 FROM applicant_sessions)
     OR EXISTS (SELECT 1 FROM inquiries) OR EXISTS (SELECT 1 FROM applicant_consents)
     OR EXISTS (SELECT 1 FROM resumes WHERE updated_at IS NOT NULL) THEN
    RAISE EXCEPTION 'DOWN_0034_HAS_DATA: 지원자 계정·세션·문의·동의 기록 또는 지원서 수정 기록이 있어 되돌릴 수 없습니다';
  END IF;
END $$;
DROP TABLE applicant_consents;
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['resumes', 'resume_educations', 'resume_awards', 'resume_careers', 'resume_certs', 'resume_trainings',
                           'resume_skills', 'resume_skill_items', 'resume_projects', 'resume_essays', 'resume_text_units'] LOOP
    EXECUTE format('DROP TRIGGER %I ON %I', t || '_actor_guard', t);
  END LOOP;
END $$;
DROP FUNCTION guard_resume_actor();
DROP TABLE inquiries;
DROP TRIGGER resumes_edit_guard ON resumes;
DROP FUNCTION guard_resume_edit();
DROP FUNCTION resume_editable(bigint, timestamptz);
ALTER TABLE resumes DROP COLUMN updated_at;
DROP TABLE applicant_sessions;
DROP TABLE applicant_accounts;

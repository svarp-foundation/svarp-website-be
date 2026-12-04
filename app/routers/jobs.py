import os
import shutil
import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, status, Header
from pydantic import ValidationError
from sqlalchemy.orm import Session
from .. import crud, schemas, models
from ..database import get_db
from .auth import get_current_admin

router = APIRouter(
    prefix="/jobs",
    tags=["jobs"],
)

UPLOAD_DIR = "uploads/resumes"
PHOTO_UPLOAD_DIR = "uploads/photos"
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(PHOTO_UPLOAD_DIR, exist_ok=True)

ALLOWED_RESUME_EXTENSIONS = {".pdf", ".docx", ".doc"}
ALLOWED_PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_RESUME_SIZE = 10 * 1024 * 1024
MAX_PHOTO_SIZE = 5 * 1024 * 1024


def _validate_upload(
    upload_file: UploadFile,
    allowed_extensions: set[str],
    max_size_bytes: int,
    type_error_message: str,
    size_error_message: str,
) -> str:
    """Validate file extension and size for an uploaded file, returning the lowercase extension."""
    ext = os.path.splitext(upload_file.filename or "")[1].lower()
    if ext not in allowed_extensions:
        raise HTTPException(status_code=400, detail=type_error_message)

    upload_file.file.seek(0, os.SEEK_END)
    file_size = upload_file.file.tell()
    upload_file.file.seek(0)
    if file_size > max_size_bytes:
        raise HTTPException(status_code=400, detail=size_error_message)

    return ext


def _save_upload(upload_file: UploadFile, dest_dir: str, job_id: str, ext: str) -> str:
    """Persist an uploaded file to disk and return its normalized relative path."""
    unique_filename = f"{job_id}_{uuid.uuid4()}{ext}"
    file_path = os.path.join(dest_dir, unique_filename)
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(upload_file.file, buffer)
    return file_path.replace(os.sep, "/")

# Public Endpoints
@router.get("/", response_model=List[schemas.Job])
async def list_active_jobs(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db)
):
    active_only = True
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ")[1]
        try:
            from ..clients.user_portal_client import user_portal_client
            validation = await user_portal_client.validate_token(token)
            if validation.get("is_valid"):
                user_id = str(validation.get("user_id"))
                user_info = await user_portal_client.get_user(user_id=user_id)
                roles = user_info.get("roles", [])
                if "admin" in roles:
                    active_only = False
        except Exception:
            pass
            
    return crud.get_jobs(db, active_only=active_only)

@router.get("/{job_id}", response_model=schemas.Job)
def get_job_details(job_id: str, db: Session = Depends(get_db)):
    job = crud.get_job(db, job_id=job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job

@router.post("/apply", response_model=schemas.JobApplication)
async def apply_for_job(
    job_id: str = Form(...),
    full_name: str = Form(...),
    email: str = Form(...),
    phone: str = Form(...),
    base_location: str = Form(...),
    key_skills: str = Form(...),
    key_skills_experience: str = Form(...),
    total_experience: str = Form(...),
    employment_type: Optional[str] = Form(None),
    company_name: Optional[str] = Form(None),
    designation: Optional[str] = Form(None),
    years: Optional[str] = Form(None),
    cover_letter: Optional[str] = Form(None),
    resume: UploadFile = File(...),
    photo: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    # Verify job exists
    job = crud.get_job(db, job_id=job_id)
    if not job or not job.is_active:
        raise HTTPException(status_code=404, detail="Job not found or inactive")

    # Validate form fields before touching the filesystem
    try:
        application_in = schemas.JobApplicationCreate(
            job_id=job_id,
            full_name=full_name.strip(),
            email=email.strip(),
            phone=phone.strip(),
            base_location=base_location.strip(),
            key_skills=key_skills.strip(),
            key_skills_experience=key_skills_experience.strip(),
            total_experience=total_experience.strip(),
            company_name=company_name.strip() if company_name and company_name.strip() else None,
            designation=designation.strip() if designation and designation.strip() else None,
            years=years.strip() if years and years.strip() else None,
            employment_type=(
                employment_type.strip()
                if employment_type and employment_type.strip()
                else job.job_type
            ),
            cover_letter=cover_letter.strip() if cover_letter and cover_letter.strip() else None,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"])

    # Validate both uploaded files before saving either
    resume_ext = _validate_upload(
        resume,
        ALLOWED_RESUME_EXTENSIONS,
        MAX_RESUME_SIZE,
        "Only PDF and Word documents (.pdf, .doc, .docx) are allowed for CV.",
        "CV file size must not exceed 10MB.",
    )
    photo_ext = _validate_upload(
        photo,
        ALLOWED_PHOTO_EXTENSIONS,
        MAX_PHOTO_SIZE,
        "Only JPG, PNG, and WEBP images are allowed for the photograph.",
        "Photograph file size must not exceed 5MB.",
    )

    resume_path = _save_upload(resume, UPLOAD_DIR, job_id, resume_ext)
    photo_path = _save_upload(photo, PHOTO_UPLOAD_DIR, job_id, photo_ext)

    return crud.create_job_application(
        db,
        application=application_in,
        resume_path=resume_path,
        photo_path=photo_path,
    )

# Admin Endpoints
@router.post("/", response_model=schemas.Job)
def create_new_job(
    job: schemas.JobCreate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(get_current_admin)
):
    return crud.create_job(db, job=job)

@router.put("/{job_id}", response_model=schemas.Job)
def update_existing_job(
    job_id: str,
    job_update: schemas.JobUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(get_current_admin)
):
    db_job = crud.update_job(db, job_id=job_id, job_update=job_update)
    if not db_job:
        raise HTTPException(status_code=404, detail="Job not found")
    return db_job

@router.delete("/{job_id}")
def delete_job_post(
    job_id: str,
    db: Session = Depends(get_db),
    admin: models.User = Depends(get_current_admin)
):
    success = crud.delete_job(db, job_id=job_id)
    if not success:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "success"}

@router.get("/applications/all", response_model=List[schemas.JobApplication])
def list_all_applications(
    job_id: Optional[str] = None,
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
    admin: models.User = Depends(get_current_admin)
):
    return crud.get_job_applications(db, skip=skip, limit=limit, job_id=job_id)

@router.patch("/applications/{application_id}/status", response_model=schemas.JobApplication)
def update_application_status(
    application_id: str,
    update: schemas.JobApplicationUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(get_current_admin)
):
    db_app = crud.update_job_application_status(db, application_id=application_id, status=update.status)
    if not db_app:
        raise HTTPException(status_code=404, detail="Application not found")
    return db_app

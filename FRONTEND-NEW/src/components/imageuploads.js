import React, { useEffect, useState, useCallback } from "react";
import { useNavigate } from "react-router-dom";
import axios from "axios";
import API_BASE_URL from "../config";
import { toast } from "react-toastify";
import ImageDragDrop from "./imagehandles"; // adjust path if needed
import styles from "../css/ImageUpload.module.css";
import useAsyncLock from "../utils/useAsyncLock";

const ImageUpload = ({
  handleNext,
  persistedFiles,
  setPersistedFiles,
  projectName,
  projectId,
}) => {
  const navigate = useNavigate();
  const [loadingIngestion, setLoadingIngestion] = useState(false);
  const [ingestionSuccess, setIngestionSuccess] = useState(false);
  const [allowSkipUpload, setAllowSkipUpload] = useState(false);
  const [error, setError] = useState("");
  const [activeProjectId, setActiveProjectId] = useState(() => projectId || localStorage.getItem("projectId"));
  const [kgReady, setKgReady] = useState(false);
  const [uploadController, setUploadController] = useState(null);
  const runLocked = useAsyncLock();

  const selectedFiles = persistedFiles;
  const setSelectedFiles = setPersistedFiles;

  useEffect(() => {
    if (projectId) {
      const id = String(projectId);
      setActiveProjectId(id);
      localStorage.setItem("projectId", id);
    }
    if (projectName) {
      localStorage.setItem("activeProjectName", projectName);
    }
  }, [projectId, projectName]);

  const uploadFlagKey = useCallback(() => {
    const id = activeProjectId || projectId || localStorage.getItem("projectId");
    const name = projectName || localStorage.getItem("activeProjectName") || "default";
    return `testify:${id || name}:ocrUploaded`;
  }, [activeProjectId, projectId, projectName]);

  const existingProjectKey = useCallback(() => {
    const id = activeProjectId || projectId || localStorage.getItem("projectId");
    const name = projectName || localStorage.getItem("activeProjectName") || "default";
    return `testify:${id || name}:existingProject`;
  }, [activeProjectId, projectId, projectName]);

  useEffect(() => {
    const flag = sessionStorage.getItem(uploadFlagKey());
    if (flag === "true") {
      setIngestionSuccess(true);
    }
    const existingFlag = sessionStorage.getItem(existingProjectKey());
    if (existingFlag === "true") {
      setAllowSkipUpload(true);
    }
  }, [uploadFlagKey, existingProjectKey]);

  const ensureActiveProject = useCallback(async () => {
    if (activeProjectId) {
      return activeProjectId;
    }
    const token = localStorage.getItem("token");
    const name = projectName || localStorage.getItem("activeProjectName");
    if (!token || !name) {
      return null;
    }
    try {
      const response = await fetch(`${API_BASE_URL}/projects/activate`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ project_name: name }),
      });
      if (!response.ok) {
        const txt = await response.text().catch(() => null);
        throw new Error(txt || `Failed to activate project (${response.status})`);
      }
      const payload = await response.json();
      const newId = payload?.project?.id ? String(payload.project.id) : null;
      if (newId) {
        setActiveProjectId(newId);
        localStorage.setItem("projectId", newId);
      }
      return newId;
    } catch (err) {
      console.error("Failed to activate project before upload:", err);
      toast.error(err.message || "Failed to activate project.");
      return null;
    }
  }, [activeProjectId, projectName]);

  useEffect(() => {
    const loadExistingImages = async () => {
      if (selectedFiles.length > 0) {
        return;
      }
      const activeId = await ensureActiveProject();
      if (!activeId) {
        return;
      }
      const token = localStorage.getItem("token");
      if (!token) {
        return;
      }
      try {
        const res = await fetch(`${API_BASE_URL}/${activeId}/uploaded-images`, {
          headers: {
            Authorization: `Bearer ${token}`,
          },
        });
        if (!res.ok) {
          return;
        }
        const data = await res.json();
        const images = Array.isArray(data?.images) ? data.images : [];
        const mapped = images.map((img) => ({
          name: img.name,
          preview: img.url?.startsWith("http") ? img.url : `${API_BASE_URL}${img.url}`,
          _remote: true,
        }));
        if (mapped.length) {
          setSelectedFiles(mapped);
          setIngestionSuccess(true);
          sessionStorage.setItem(uploadFlagKey(), "true");
        }
      } catch (err) {
        console.error("Failed to load uploaded images:", err);
      }
    };

    loadExistingImages();
  }, [ensureActiveProject, selectedFiles.length, setSelectedFiles, uploadFlagKey]);

  const uploadScreensToKnowledgeGraph = useCallback(async (files, activeId, signal) => {
    if (!files.length) {
      return null;
    }
    const kgFormData = new FormData();
    files.forEach((file) => {
      kgFormData.append("images", file);
    });
    if (activeId) {
      kgFormData.append("project_id", activeId);
    }
    kgFormData.append("auto_infer", "false");
    const token = localStorage.getItem("token");
    const headers = { "Content-Type": "multipart/form-data" };
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    const response = await axios.post(`${API_BASE_URL}/graphs/screens/upload`, kgFormData, { headers, signal });
    return response.status === 200;
  }, []);

  const handleFileChange = async (e) => {
    const inputFiles = Array.from(e.target.files);
    let allProcessedFiles = [];

    for (const file of inputFiles) {
      if (file.type.startsWith("image/")) {
        const previewFile = new File([file], file.name, { type: file.type });
        previewFile.preview = URL.createObjectURL(previewFile);
        allProcessedFiles.push(previewFile);
      } else if (file.name.endsWith(".zip")) {
        try {
          const JSZip = (await import("jszip")).default;
          const zip = await JSZip.loadAsync(file);

          for (const zipEntry of Object.values(zip.files)) {
            if (
              !zipEntry.dir &&
              /\.(jpe?g|png|gif|bmp|webp)$/i.test(zipEntry.name)
            ) {
              const blob = await zipEntry.async("blob");
              const imageFile = new File([blob], zipEntry.name, {
                type: blob.type,
              });
              imageFile.preview = URL.createObjectURL(imageFile);
              allProcessedFiles.push(imageFile);
            }
          }
        } catch (err) {
          toast.error("Failed to extract ZIP file.");
        }
      } else {
        toast.warn(`${file.name} is not a valid image or ZIP file.`);
      }
    }

    setSelectedFiles((prev) => [...prev, ...allProcessedFiles]);
  };

  const handleContinue = async () => {
    setLoadingIngestion(true);
    setError("");
    setIngestionSuccess(false);

    if (selectedFiles.length === 0) {
      toast.warn("Please upload at least one file.");
      setLoadingIngestion(false);
      return;
    }

    const formData = new FormData();
    const localFiles = selectedFiles.filter((file) => !file._remote);
    if (localFiles.length === 0) {
      toast.info("No new images to upload. Skipping upload.");
      setAllowSkipUpload(true);
      setIngestionSuccess(true);
      sessionStorage.setItem(uploadFlagKey(), "true");
      setLoadingIngestion(false);
      return;
    }
    localFiles.forEach((file) => {
      formData.append("images", file);
    });

    const orderedImageNames = selectedFiles.map((file) => file.name);
    formData.append("ordered_images", JSON.stringify({ ordered_images: orderedImageNames }));

    const controller = new AbortController();
    setUploadController(controller);
    try {
      const activeId = await ensureActiveProject();
      if (!activeId) {
        throw new Error("No active project. Please start a project first.");
      }
      try {
        const kgUploaded = await uploadScreensToKnowledgeGraph(localFiles, activeId, controller.signal);
        if (kgUploaded) {
          setKgReady(true);
          toast.success("Screens saved for knowledge graph.");
        }
      } catch (kgError) {
        if (kgError?.name === "CanceledError" || kgError?.code === "ERR_CANCELED") {
          throw kgError;
        }
        console.error("Knowledge graph upload failed:", kgError);
        toast.error(`Knowledge graph upload failed: ${kgError?.message || "Please try again."}`);
      }
      const token = localStorage.getItem("token");
      const response = await axios.post(
        `${API_BASE_URL}/${activeId}/upload-image`,
        formData,
        {
          headers: {
            "Content-Type": "multipart/form-data",
            Authorization: `Bearer ${token}`,
          },
          signal: controller.signal,
        }
      );

      if (response.status === 200) {
        toast.success("OCR extracted successfully.");
        setIngestionSuccess(true);
        setKgReady(true);
        sessionStorage.setItem(uploadFlagKey(), "true");
      }
    } catch (error) {
      if (error?.name === "CanceledError" || error?.code === "ERR_CANCELED") {
        setError("Upload canceled.");
        toast.info("Upload canceled.");
      } else {
        console.error("Error uploading files:", error);
        setError(error?.message || "Please try again.");
        toast.error(`Error uploading files: ${error?.message || "Please try again."}`);
      }
    } finally {
      setLoadingIngestion(false);
      setUploadController(null);
    }
  };

  const handleCancelUpload = () => {
    if (uploadController) {
      uploadController.abort();
      setUploadController(null);
      setLoadingIngestion(false);
    }
  };

  const handleOpenKnowledgeGraph = async () => {
    const activeId = await ensureActiveProject();
    if (!activeId) {
      toast.error("Please start or activate a project before opening the graph editor.");
      return;
    }
    navigate("/knowledge-graph", { state: { projectId: activeId, projectName } });
  };

  return (
    <div className={styles.imageUploadContainer}>
      <div className={styles.uploadBox}>
        <h2 className={styles.uploadTitle}>Upload Designs</h2>
        <p className={styles.uploadSubtitle}>
          Upload screenshots or visual designs of your application
        </p>

        <div className={styles.dropzone}>
          <input
            id="file-upload"
            type="file"
            accept="image/*,.zip"
            multiple
            style={{ display: "none" }}
            onChange={handleFileChange}
          />

          <i className={`fa-solid fa-cloud-arrow-up ${styles.uploadIcon}`}></i>

          <h3 className={styles.uploadText}>
            Upload Design Files
          </h3>

          <p className={styles.uploadInstructions}>
            Click the button below to select your files
          </p>

          <button
            onClick={() => document.getElementById("file-upload").click()}
            className={styles.selectFilesButton}
          >
            <i className={`fa-solid fa-upload ${styles.selectFilesButtonIcon}`}></i>
            <span className={styles.selectFilesButtonText}>Select Files</span>
          </button>
        </div>

        {selectedFiles.length > 0 && (
          <div style={{ marginTop: "20px" }}>
            <ImageDragDrop files={selectedFiles} setFiles={setSelectedFiles} />
          </div>
        )}

        {error && <p className={styles.errorText}>{error}</p>}

        {ingestionSuccess && (
          <div className={styles.successMessage}>
            OCR extracted successfully.
          </div>
        )}

        <div className={styles.actionButtons}>
          <button
            onClick={() => runLocked(handleContinue)}
            disabled={loadingIngestion}
            className={styles.uploadImagesButton}
          >
            {loadingIngestion ? <div className={styles.spinner}></div> : "Upload Images"}
          </button>
          <button
            onClick={() => runLocked(handleCancelUpload)}
            disabled={!loadingIngestion}
            className={styles.cancelButton}
          >
            Cancel Upload
          </button>
          <button
            onClick={() => runLocked(handleOpenKnowledgeGraph)}
            disabled={!kgReady && !ingestionSuccess}
            className={styles.uploadImagesButton}
          >
            Generate Knowledge Graph
          </button>
        </div>
      </div>

      <div className={styles.nextButtonContainer}>
        <button
          onClick={() => runLocked(handleNext)}
          disabled={!ingestionSuccess && !allowSkipUpload}
          className={styles.nextButton}
        >
          Next <i className="fa-solid fa-angle-right"></i>
        </button>
      </div>
    </div>
  );
};

export default ImageUpload;



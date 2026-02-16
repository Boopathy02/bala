import React, { useMemo, useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import axios from "axios";
import API_BASE_URL from "../config";
import { toast } from "react-toastify";
import styles from "../css/Execute.module.css";
import useAsyncLock from "../utils/useAsyncLock";


const QualitySparkline = ({ data = [] }) => {
  const points = useMemo(() => {
    if (!data.length) return "";
    const values = data.map((item) => item.pass_rate ?? 0);
    const chartValues = values.length === 1 ? [values[0], values[0]] : values;
    const max = Math.max(...chartValues);
    const min = Math.min(...chartValues);
    const span = max - min || 1;
    return chartValues
      .map((value, index) => {
        const x = (index / (chartValues.length - 1 || 1)) * 100;
        const y = 100 - ((value - min) / span) * 100;
        return `${x},${y}`;
      })
      .join(" ");
  }, [data]);

  if (!points) {
    return <div className={styles.metricsSparklinePlaceholder}>No data</div>;
  }

  return (
    <svg viewBox="0 0 100 100" className={styles.metricsSparkline}>
      <polyline
        points={points}
        fill="none"
        stroke="var(--color-primary)"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
};

const Execute = ({ onBack, fullTestData, projectName,
  projectId, }) => {
  const navigate = useNavigate();
  const [loadingExecution, setLoadingExecution] = useState(false);
  const [runningTestName, setRunningTestName] = useState("");
  const [executionSuccess, setExecutionSuccess] = useState(false);
  const [executionError, setExecutionError] = useState(false);
  const [error, setError] = useState("");
  const [acResults, setAcResults] = useState(null);

  const [reportLoading, setReportLoading] = useState(false);
  const [visualizerImages, setVisualizerImages] = useState([]);
  const [visualizerLoading, setVisualizerLoading] = useState(false);
  const [visualizerError, setVisualizerError] = useState("");
  const [showVisualizer, setShowVisualizer] = useState(false);
  const [visualizerMode, setVisualizerMode] = useState("idle"); // idle | interactive | images
  const [visualizerDashboardUrl, setVisualizerDashboardUrl] = useState("");

  const [metrics, setMetrics] = useState(null);
  const [metricsLoading, setMetricsLoading] = useState(false);
  const [metricsError, setMetricsError] = useState("");
  const [plannedTests, setPlannedTests] = useState([]);
  const [plannedTestsProjectId, setPlannedTestsProjectId] = useState(null);
  const [plannedTestsProjectName, setPlannedTestsProjectName] = useState("");
  const runLocked = useAsyncLock();

  const [executionFilters, setExecutionFilters] = useState({
    ui: { regression: false, functional: false },
    accessibility: { regression: false, functional: false },
    security: { regression: false, functional: false },
  });
  const [categorySelections, setCategorySelections] = useState({
    accessibility: false,
    security: false,
  });
  const [useUpdatedExecutionByCategory, setUseUpdatedExecutionByCategory] = useState({
    ui: false,
    accessibility: false,
    security: false,
  });
  const [tagCounts, setTagCounts] = useState({});
  const [filtersExpanded, setFiltersExpanded] = useState({
    ui: true,
    accessibility: false,
    security: false,
  });
  const [testPageIndex, setTestPageIndex] = useState(1);
  const testsPerPage = 8;

  const hasSelectedTags = useMemo(() => {
    const uiSelected = Object.values(executionFilters.ui).some(Boolean);
    return uiSelected || categorySelections.accessibility || categorySelections.security;
  }, [executionFilters, categorySelections]);

  const hasUpdatedSelection = useMemo(
    () => Object.values(useUpdatedExecutionByCategory).some(Boolean),
    [useUpdatedExecutionByCategory]
  );

  const [activeProjectId, setActiveProjectId] = useState(() => projectId || localStorage.getItem("projectId"));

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

  const getStorageKey = (suffix) => {
    const id = projectId || localStorage.getItem("projectId") || "default";
    return `testify:${id}:execute:${suffix}`;
  };

  useEffect(() => {
    try {
      const saved = sessionStorage.getItem(getStorageKey("state"));
      if (saved) {
        const parsed = JSON.parse(saved);
        if (Array.isArray(parsed.plannedTests)) {
          setPlannedTests(parsed.plannedTests);
        }
        if (parsed.acResults) {
          setAcResults(parsed.acResults);
        }
        if (typeof parsed.error === "string") {
          setError(parsed.error);
        }
        if (parsed.tagCounts) {
          setTagCounts(parsed.tagCounts);
        }
        if (parsed.executionFilters) {
          setExecutionFilters(parsed.executionFilters);
        }
        if (parsed.categorySelections) {
          setCategorySelections(parsed.categorySelections);
        }
        if (parsed.useUpdatedExecutionByCategory) {
          setUseUpdatedExecutionByCategory(parsed.useUpdatedExecutionByCategory);
        }
        if (typeof parsed.testPageIndex === "number") {
          setTestPageIndex(parsed.testPageIndex);
        }
      }
    } catch (err) {
      console.warn("Failed to restore execute state:", err);
    }
  }, []);

  useEffect(() => {
    try {
      const payload = {
        plannedTests,
        acResults,
        error,
        tagCounts,
        executionFilters,
        categorySelections,
        useUpdatedExecutionByCategory,
        testPageIndex,
      };
      sessionStorage.setItem(getStorageKey("state"), JSON.stringify(payload));
    } catch (err) {
      console.warn("Failed to persist execute state:", err);
    }
  }, [
    plannedTests,
    acResults,
    error,
    tagCounts,
    executionFilters,
    categorySelections,
    useUpdatedExecutionByCategory,
    testPageIndex,
  ]);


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

  const formatServerError = (err, fallbackMessage) => {
    const detail =
      err?.response?.data?.detail ??
      err?.response?.data?.message ??
      err?.response?.data ??
      err?.message;
    if (typeof detail === "object") {
      try {
        return JSON.stringify(detail);
      } catch {
        return fallbackMessage;
      }
    }
    return detail || fallbackMessage;
  };

  useEffect(() => {
    if (!hasSelectedTags && !hasUpdatedSelection) {
      setPlannedTests([]);
      setPlannedTestsProjectId(null);
      setPlannedTestsProjectName("");
      setTagCounts({});
      setTestPageIndex(1);
      return;
    }

    const timer = setTimeout(async () => {
      try {
        const selectedTags = {
          ui: Object.keys(executionFilters.ui).filter((tag) => executionFilters.ui[tag]),
          accessibility: categorySelections.accessibility ? ["__all__"] : [],
          security: categorySelections.security ? ["__all__"] : [],
        };
        const activeId = await ensureActiveProject();
        if (!activeId) {
          throw new Error("No active project. Please start a project first.");
        }
        const token = localStorage.getItem("token");
        const res = await axios.post(`${API_BASE_URL}/${activeId}/rag/preview-tests`, {
          tags: selectedTags,
          use_test_plan: hasUpdatedSelection ? useUpdatedExecutionByCategory : false,
        } , {
        headers: {
          Authorization: `Bearer ${token}`,
        }});
        const data = res.data || {};
        if (Array.isArray(data.planned_tests)) {
          setPlannedTests(data.planned_tests);
          setTestPageIndex(1);
        }
        if (data.project_id) {
          setPlannedTestsProjectId(data.project_id);
        }
        if (data.project_name) {
          setPlannedTestsProjectName(data.project_name);
        }
        if (data.tag_counts) {
          setTagCounts(data.tag_counts);
        } else {
          setTagCounts({});
        }
      } catch (err) {
        setError(formatServerError(err, "Failed to preview planned tests."));
      }
    }, 250);

    return () => clearTimeout(timer);
  }, [executionFilters, categorySelections, useUpdatedExecutionByCategory, hasSelectedTags, hasUpdatedSelection]);

  const executeStoryTest = async (testsToRun = null, forcedCategory = null) => {
    const hasSingleTest = Array.isArray(testsToRun) && testsToRun.length > 0;
    const plannedRunNames =
      !hasSingleTest && flatPlannedTests.length
        ? Array.from(new Set(flatPlannedTests.map((item) => item.testName)))
        : [];
    setLoadingExecution(true);
    setError("");
    setPlannedTests([]);
    setPlannedTestsProjectId(null);
    setPlannedTestsProjectName("");
    setTestPageIndex(1);
    setExecutionSuccess(false);
    setExecutionError(false);
    setAcResults(null);
    if (hasSingleTest) {
      setRunningTestName(testsToRun[0]);
    }

    try {
      // Calls the correct RAG runner endpoint using POST
      const baseTags = {
        ui: Object.keys(executionFilters.ui).filter((tag) => executionFilters.ui[tag]),
        accessibility: categorySelections.accessibility ? ["__all__"] : [],
        security: categorySelections.security ? ["__all__"] : [],
      };
      const selectedTags = forcedCategory
        ? {
          ui: [],
          accessibility: [],
          security: [],
          [forcedCategory]: ["__all__"],
        }
        : baseTags;
      const useUpdated = hasSingleTest || plannedRunNames.length
        ? false
        : Object.values(useUpdatedExecutionByCategory).some(Boolean);
      const payload = {
        tags: selectedTags,
        use_test_plan: useUpdated ? useUpdatedExecutionByCategory : false,
      };
      if (hasSingleTest) {
        payload.tests_to_run = testsToRun;
      } else if (plannedRunNames.length) {
        payload.tests_to_run = plannedRunNames;
      }
      const activeId = await ensureActiveProject();
      if (!activeId) {
        throw new Error("No active project. Please start a project first.");
      }
      const token = localStorage.getItem("token");
      const res = await axios.post(`${API_BASE_URL}/${activeId}/rag/run-generated-story-test`, payload, {
        headers: {
          Authorization: `Bearer ${token}`,
        },
      });
      const data = res.data;

      if (!data) {
        throw new Error("No response data returned from server");
      }

      if (Array.isArray(data.planned_tests)) {
        setPlannedTests(data.planned_tests);
        setTestPageIndex(1);
      }
      // No toast listing all test paths; keep only pass/fail status.
      if (data.project_id) {
        setPlannedTestsProjectId(data.project_id);
      }
      if (data.project_name) {
        setPlannedTestsProjectName(data.project_name);
      }
      if (data.ac) {
        setAcResults(data.ac);
      }

      let status = typeof data.status === "string" ? data.status.toUpperCase() : "";
      if (!status && Array.isArray(data.results) && data.results.length) {
        const hasFail = data.results.some((item) => (item?.status || "").toUpperCase() !== "PASS");
        status = hasFail ? "FAIL" : "PASS";
      }
      if (status === "PASS") {
        toast.success("Test executed successfully.");
        setExecutionSuccess(true);
      } else if (status === "FAIL" || status === "ERROR") {
        toast.error(`Test failed. Check logs for details.`);
        setExecutionError(true);
      } else {
        toast.warn(`Test completed with status: ${data.status || "UNKNOWN"}`);
        setExecutionError(true);
      }

      // After execution, refresh the metrics dashboard
      await fetchMetrics();

    } catch (err) {
      const formattedError = formatServerError(err, "Error executing the test script.");
      setError(formattedError);
      setExecutionError(true);
      toast.error(formattedError);
    } finally {
      setLoadingExecution(false);
      setRunningTestName("");
    }
  };

  const viewReport = async () => {
    setReportLoading(true);
    setError("");
    setPlannedTests([]);
    const activeId = await ensureActiveProject();
    if (!activeId) {
      throw new Error("No active project. Please start a project first.");
    }
    try {
      const reportUrl = `${API_BASE_URL}/reports/view/${activeId}/`;
      window.open(reportUrl, "_blank", "noopener,noreferrer");
    } catch (err) {
      setError(formatServerError(err, "Failed to open report"));
    } finally {
      setReportLoading(false);
    }
  };

  const formatVisualizerAssetUrl = (url) => {
    if (!url) return "";
    if (/^https?:\/\//i.test(url)) {
      return url;
    }
    const base = API_BASE_URL.endsWith("/") ? API_BASE_URL.slice(0, -1) : API_BASE_URL;
    const path = url.startsWith("/") ? url : `/${url}`;
    return `${base}${path}`;
  };

  const loadVisualizerContent = async () => {
    if (visualizerLoading) {
      return;
    }
    setVisualizerLoading(true);
    setVisualizerError("");
    try {
      const res = await axios.get(`${API_BASE_URL}/visualizer/images`);
      const images = Array.isArray(res.data?.images) ? res.data.images : [];
      const dashboardPath = res.data?.interactive_dashboard;

      if (dashboardPath) {
        const absoluteDashboard = formatVisualizerAssetUrl(dashboardPath);
        setVisualizerDashboardUrl(`${absoluteDashboard}?t=${Date.now()}`);
        setVisualizerMode("interactive");
        setVisualizerImages([]);
      } else {
        setVisualizerImages(images);
        setVisualizerMode("images");
      }

      setShowVisualizer(true);
    } catch (err) {
      setVisualizerError(formatServerError(err, "Failed to load visualizations."));
    } finally {
      setVisualizerLoading(false);
    }
  };

  const closeVisualizer = () => {
    setShowVisualizer(false);
    setVisualizerError("");
  };

  const handleToggleVisualizer = async () => {
    if (visualizerLoading) {
      return;
    }
    if (showVisualizer) {
      closeVisualizer();
      return;
    }

    if (visualizerMode === "idle") {
      await loadVisualizerContent();
      return;
    }

    setShowVisualizer(true);
  };

  const handleRefreshVisualizer = async () => {
    if (visualizerLoading) {
      return;
    }
    if (visualizerMode === "interactive" && visualizerDashboardUrl) {
      const baseUrl = visualizerDashboardUrl.split("?")[0];
      setVisualizerDashboardUrl(`${baseUrl}?t=${Date.now()}`);
      return;
    }
    await loadVisualizerContent();
  };

  const formatPercent = (value) => `${Math.round((value ?? 0) * 100)}%`;
  const formatCount = (value) => (value ?? 0);
  const summary = metrics?.self_healing_summary || {};
  const periods = metrics?.periods || {};
  const latestStatus = metrics?.latest_run?.status_counts || {};
  const selfHealing = metrics?.self_healing_reports || {};
  const healingStrategies = selfHealing.strategy_usage || [];
  const healingSteps = selfHealing.healing_steps_per_feature || [];
  const healingHistory = selfHealing.history || [];

  const fetchMetrics = async () => {
    setMetricsLoading(true);
    setMetricsError("");
    try {
      const res = await axios.get(`${API_BASE_URL}/metrics/dashboard`);
      setMetrics(res.data);
    } catch (err) {
      setMetricsError(formatServerError(err, "Unable to load quality metrics."));
    } finally {
      setMetricsLoading(false);
    }
  };

  useEffect(() => {
    fetchMetrics();
  }, []);

  const toggleExecutionTag = (category, tag) => {
    setExecutionFilters((prev) => ({
      ...prev,
      [category]: {
        ...prev[category],
        [tag]: !prev[category][tag],
      },
    }));
  };

  const toggleFilterSection = (category) => {
    setFiltersExpanded((prev) => ({
      ...prev,
      [category]: !prev[category],
    }));
  };

  const toggleUpdatedExecution = (category) => {
    setUseUpdatedExecutionByCategory((prev) => ({
      ...prev,
      [category]: !prev[category],
    }));
  };

  const handleOpenTestFile = (filePath) => {
    if (!plannedTestsProjectId || !filePath) {
      return;
    }
    navigate("/editor", {
      state: {
        openFile: {
          projectId: plannedTestsProjectId,
          projectName: plannedTestsProjectName,
          path: filePath,
        },
      },
    });
  };

  const flatPlannedTests = useMemo(() => {
    if (!plannedTests.length) {
      return [];
    }
    const flattened = [];
    plannedTests.forEach((plan) => {
      const tests = plan.tests || [];
      const category = plan.category || "ui";
      const scriptKey = plan.script || plan.script_path || plan.name || "";
      tests.forEach((testName) => {
        const filePath =
          plan.test_files?.find((item) => item.name === testName)?.path || plan.script_path;
        flattened.push({
          category,
          scriptKey,
          script_path: plan.script_path,
          test_files: plan.test_files,
          testName,
          filePath,
        });
      });
    });
    return flattened;
  }, [plannedTests]);

  const totalPlannedCount = flatPlannedTests.length;
  const totalPages = Math.max(1, Math.ceil(totalPlannedCount / testsPerPage));
  const pagedPlans = useMemo(() => {
    if (!flatPlannedTests.length) {
      return [];
    }
    const start = (testPageIndex - 1) * testsPerPage;
    const pageItems = flatPlannedTests.slice(start, start + testsPerPage);
    const grouped = new Map();
    pageItems.forEach((item) => {
      const key = `${item.category}:${item.scriptKey}`;
      if (!grouped.has(key)) {
        grouped.set(key, {
          category: item.category,
          script: item.scriptKey,
          script_path: item.script_path,
          test_files: item.test_files,
          tests: [],
        });
      }
      grouped.get(key).tests.push({ name: item.testName, path: item.filePath });
    });
    return Array.from(grouped.values());
  }, [flatPlannedTests, testPageIndex, testsPerPage]);

  return (
    <div className={styles.executeContainer}>
      <div className={styles.contentBox}>
        {/* Heading Section */}
        <h3 className={styles.heading}>
          <i className={`fa-solid fa-code ${styles.headingIcon}`}></i>
          Generate Scripts
        </h3>
        <p className={styles.subheading}>Configure framework and generate test scripts</p>

        {/* Icon & Description */}
        <div className={styles.centerContent}>
          <div className={styles.mainIcon}>
            <i className="fa-solid fa-code"></i>
          </div>
          <h2 className={styles.mainTitle}>Generate Test Scripts</h2>
          <p className={styles.mainDescription}>
            Your test scripts will be generated based on the uploaded designs and user stories.
          </p>
        </div>


        {/* Action Buttons: Report + Execute + Visualize */}
        <div className={styles.executeButtonContainer}>
          <div className={styles.tagFilterBox}>
            <div className={styles.tagFilterTitle}>Execution filters</div>
            <div className={styles.tagDropdownList}>
              {[
                { id: "ui", label: "UI" },
                { id: "accessibility", label: "Accessibility" },
                { id: "security", label: "Security" },
              ].map((section) => (
                <div
                  key={section.id}
                  className={`${styles.tagDropdown} ${styles[`tagDropdown${section.id.charAt(0).toUpperCase()}${section.id.slice(1)}`]}`}
                >
                  <button
                    type="button"
                    className={styles.tagDropdownToggle}
                    onClick={() => toggleFilterSection(section.id)}
                  >
                    <span>{section.label}</span>
                    <i
                      className={`fa-solid fa-chevron-${filtersExpanded[section.id] ? "up" : "down"}`}
                      aria-hidden="true"
                    />
                  </button>
                  {filtersExpanded[section.id] && (
                    <>
                      {section.id === "ui" ? (
                        <>
                          <div className={styles.tagFilterGrid}>
                            {["regression", "functional"].map((tag) => {
                              const count = tagCounts?.[section.id]?.[tag] ?? 0;
                              return (
                                <label key={`${section.id}-${tag}`} className={styles.tagFilterItem}>
                                  <input
                                    type="checkbox"
                                    className={styles.tagCheckbox}
                                    checked={executionFilters[section.id][tag]}
                                    onChange={() => toggleExecutionTag(section.id, tag)}
                                  />
                                  <span>
                                    {tag.charAt(0).toUpperCase() + tag.slice(1)}
                                    {executionFilters[section.id][tag] ? ` (${count})` : ""}
                                  </span>
                                </label>
                              );
                            })}
                          </div>
                          <label className={styles.executionPlanToggle}>
                            <input
                              type="checkbox"
                              checked={useUpdatedExecutionByCategory[section.id]}
                              onChange={() => toggleUpdatedExecution(section.id)}
                            />
                            Run only updated tests (from last changes)
                          </label>
                        </>
                      ) : (
                        <label className={styles.executionPlanToggle}>
                          <input
                            type="checkbox"
                            checked={categorySelections[section.id]}
                            onChange={() =>
                              setCategorySelections((prev) => ({
                                ...prev,
                                [section.id]: !prev[section.id],
                              }))
                            }
                          />
                          Include {section.label} tests
                          {categorySelections[section.id]
                            ? ` (${plannedTests
                              .filter((plan) => plan.category === section.id)
                              .reduce((total, plan) => total + (plan.tests?.length || 0), 0)})`
                            : ""}
                        </label>
                      )}
                    </>
                  )}
                </div>
              ))}
            </div>
          </div>
          <div className={styles.actionButtons}>
            <button onClick={() => runLocked(viewReport)} disabled={reportLoading} className={styles.reportButton}>
              {reportLoading ? (
                <>
                  <span className="globalSpinner" aria-hidden="true"></span>
                  Opening report...
                </>
              ) : (
                "Report"
              )}
            </button>

            <button onClick={() => runLocked(executeStoryTest)} disabled={loadingExecution} className={styles.executeButton}>
              {loadingExecution ? (
                <>
                  <span className="globalSpinner" aria-hidden="true"></span>
                  Executing...
                </>
              ) : (
                "Execute"
              )}
            </button>

          </div>
          {error && <div className={styles.errorLog}>{error}</div>}
          {acResults && (
            <div className={styles.acResultsCard}>
              <div className={styles.acResultsHeader}>
                <h4>Acceptance Criteria</h4>
                <span>{acResults.overall_status || "UNKNOWN"}</span>
              </div>
              {Array.isArray(acResults.details) && acResults.details.length ? (
                <ul className={styles.acResultsList}>
                  {acResults.details.map((item, idx) => (
                    <li key={`${idx}-${item.ac}`}>
                      <strong>{item.status}</strong> {item.ac}
                      {item.reason ? <span className={styles.acResultsReason}> - {item.reason}</span> : null}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className={styles.acResultsEmpty}>No acceptance criteria detected.</p>
              )}
            </div>
          )}
          {plannedTests.length > 0 && (
            <div className={styles.executionPlan}>
              <div className={styles.executionPlanHeader}>
                <h4>Planned test cases</h4>
                <span>
                  {totalPlannedCount} selected
                </span>
              </div>
              {pagedPlans.map((plan) => (
                <div key={`${plan.category}-${plan.script}`} className={styles.executionPlanBlock}>
                  <strong>{(plan.category || "ui").toUpperCase()}</strong>
                  {plan.tests && plan.tests.length ? (
                    <ul>
                      {plan.tests.map((testItem) => {
                        const testName = testItem?.name ?? testItem;
                        const filePath = testItem?.path;
                        return (
                          <li key={`${plan.category}-${testName}`}>
                            <div className={styles.executionPlanItem}>
                              {filePath ? (
                                <button
                                  type="button"
                                  className={styles.executionPlanLink}
                                  onClick={() => handleOpenTestFile(filePath)}
                                >
                                  {testName}
                                </button>
                              ) : (
                                <span className={styles.executionPlanName}>{testName}</span>
                              )}
                              <button
                                type="button"
                                className={styles.executionPlanRunButton}
                                onClick={() => runLocked(() => executeStoryTest([testName], plan.category || "ui"))}
                                disabled={loadingExecution || runningTestName === testName}
                              >
                                {runningTestName === testName ? "Executing..." : "Execute"}
                              </button>
                            </div>
                          </li>
                        );
                      })}
                    </ul>
                  ) : (
                    <p>No matching tests for the selected tags.</p>
                  )}
                </div>
              ))}
              {totalPages > 1 && (
                <div className={styles.executionPagination}>
                  <button
                    type="button"
                    className={`${styles.executionPageButton} ${styles.executionPagePrev}`}
                    onClick={() => setTestPageIndex((prev) => Math.max(1, prev - 1))}
                    disabled={testPageIndex === 1}
                  >
                    <i className="fa-solid fa-angle-left"></i>
                    Prev
                  </button>
                  <span className={styles.executionPageInfo}>
                    Page {testPageIndex} of {totalPages}
                  </span>
                  <button
                    type="button"
                    className={`${styles.executionPageButton} ${styles.executionPageNext}`}
                    onClick={() => setTestPageIndex((prev) => Math.min(totalPages, prev + 1))}
                    disabled={testPageIndex === totalPages}
                  >
                    Next
                    <i className="fa-solid fa-angle-right"></i>
                  </button>
                </div>
              )}
            </div>
          )}

          {showVisualizer && (
            <div className={styles.visualizerPanel}>
              <div className={styles.visualizerPanelHeader}>
                <h4>Allure Visualizations</h4>
                <button type="button" onClick={closeVisualizer} className={styles.visualizerPanelClose}>
                  Close
                </button>
              </div>
              {visualizerLoading && (
                <p className={styles.visualizerStatus}>
                  <span className="globalSpinner" aria-hidden="true"></span>
                  Fetching the latest visualizations...
                </p>
              )}
              {visualizerError && <p className={styles.visualizerError}>{visualizerError}</p>}
              {!visualizerLoading && !visualizerError && (
                <div className={styles.visualizerToolbar}>
                  <span>
                    {visualizerMode === "interactive"
                      ? "Interactive Plotly dashboard"
                      : visualizerImages.length
                        ? "Static chart snapshots"
                        : "No visualizations detected yet"}
                  </span>
                  <div className={styles.visualizerToolbarActions}>
                    <button type="button" onClick={() => runLocked(handleRefreshVisualizer)}>
                      Refresh
                    </button>
                    {visualizerMode === "interactive" && visualizerDashboardUrl && (
                      <a
                        href={visualizerDashboardUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        Open full screen
                      </a>
                    )}
                  </div>
                </div>
              )}
              {!visualizerLoading && !visualizerError && (
                visualizerMode === "interactive" && visualizerDashboardUrl ? (
                  <div className={styles.visualizerIframeWrapper}>
                    <iframe
                      key={visualizerDashboardUrl}
                      src={visualizerDashboardUrl}
                      title="Interactive Allure dashboard"
                      className={styles.visualizerIframe}
                      loading="lazy"
                    />
                  </div>
                ) : visualizerImages.length ? (
                  <div className={styles.visualizerGrid}>
                    {visualizerImages.map((image) => (
                      <div key={image.name} className={styles.visualizerCard}>
                        <img
                          src={formatVisualizerAssetUrl(image.url)}
                          alt={image.name}
                          className={styles.visualizerImage}
                        />
                        <span className={styles.visualizerCaption}>{image.name}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className={styles.visualizerStatus}>
                    No visualizations found yet. Run the Allure visualizer or execute tests to generate charts under
                    the backend's allure_reports folder.
                  </p>
                )
              )}
            </div>
          )}
        </div>
      </div>

      {/* Back Button */}
      <div className={styles.backButtonContainer}>
        <button onClick={onBack} className={styles.backButton}>
          <i className="fa-solid fa-angle-left"></i>
          Back
        </button>
      </div>
    </div>
  );
};

export default Execute;


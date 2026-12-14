<template>
	<div class="space-y-4 p-5">
		<div class="flex space-x-4">
			<FormControl
				class="ml-auto w-32"
				type="select"
				:options="durationOptions"
				v-model="duration"
			/>
		</div>
		<ErrorMessage
			:message="
				$resources.analytics.error ||
				$resources.advancedAnalytics.error ||
				$resources.infrastructureHealth.error
			"
		/>

		<div class="grid grid-cols-1 gap-5 sm:grid-cols-2">
			<AnalyticsCard title="Daily Usage">
				<LineChart
					type="time"
					title="Usage Counter"
					:key="usageCounterData"
					:data="usageCounterData"
					unit="seconds"
					:chartTheme="[$theme.colors.purple[500]]"
					:loading="$resources.analytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>

			<AnalyticsCard title="Uptime">
				<SiteUptime
					:data="$resources.analytics?.data?.uptime"
					:loading="$resources.analytics.loading"
					:duration-label="durationLabel"
					class="h-[15.55rem] p-2 pb-3"
				/>
				<template #action>
					<span class="text-lg text-gray-700">
						{{ averageUptime($resources.analytics?.data?.uptime) }}
					</span>
				</template>
			</AnalyticsCard>

			<AnalyticsCard v-if="usesCloudWatch" title="Homepage Availability">
				<SiteUptime
					:data="homepageUptimeData"
					:loading="$resources.analytics.loading"
					:duration-label="durationLabel"
					class="h-[15.55rem] p-2 pb-3"
				/>
				<template #action>
					<span class="text-lg text-gray-700">
						{{ averageUptime(homepageUptimeData) }}
					</span>
				</template>
			</AnalyticsCard>

			<AnalyticsCard title="Requests">
				<LineChart
					type="time"
					title="Requests"
					:key="requestCountData"
					:data="requestCountData"
					unit="requests"
					:chartTheme="[$theme.colors.green[500]]"
					:loading="$resources.analytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
				<template #action>
					<router-link
						class="text-base text-gray-600 hover:text-gray-700"
						:to="{ name: 'Site Performance Request Logs' }"
					>
						Request Log Report →
					</router-link>
				</template>
			</AnalyticsCard>

			<AnalyticsCard title="Requests CPU Usage">
				<LineChart
					type="time"
					title="Requests CPU Usage"
					:key="requestTimeData"
					:data="requestTimeData"
					unit="seconds"
					:chartTheme="[$theme.colors.yellow[500]]"
					:loading="$resources.analytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>
		</div>

		<template v-if="canViewInfrastructureHealth">
			<h2 class="!mt-6 text-lg font-semibold">Infrastructure</h2>
			<div class="grid grid-cols-1 gap-5 sm:grid-cols-2">
				<AnalyticsCard title="App Server CPU">
					<LineChart
						type="time"
						title="App Server CPU"
						:key="serverCpuData"
						:data="serverCpuData"
						unit="%"
						:chartTheme="[$theme.colors.blue[500]]"
						:loading="$resources.infrastructureHealth.loading"
						:showCard="false"
						class="h-[15.55rem] p-2 pb-3"
					/>
				</AnalyticsCard>

				<AnalyticsCard title="App Server Memory">
					<LineChart
						type="time"
						title="App Server Memory"
						:key="serverMemoryData"
						:data="serverMemoryData"
						unit="%"
						:chartTheme="[$theme.colors.purple[500]]"
						:loading="$resources.infrastructureHealth.loading"
						:showCard="false"
						class="h-[15.55rem] p-2 pb-3"
					/>
				</AnalyticsCard>

				<AnalyticsCard title="App Server Disk">
					<LineChart
						type="time"
						title="App Server Disk"
						:key="serverDiskData"
						:data="serverDiskData"
						unit="%"
						:chartTheme="[$theme.colors.yellow[500]]"
						:loading="$resources.infrastructureHealth.loading"
						:showCard="false"
						class="h-[15.55rem] p-2 pb-3"
					/>
				</AnalyticsCard>

				<AnalyticsCard title="Database CPU">
					<LineChart
						type="time"
						title="Database CPU"
						:key="dbCpuData"
						:data="dbCpuData"
						unit="%"
						:chartTheme="[$theme.colors.red[500]]"
						:loading="$resources.infrastructureHealth.loading"
						:showCard="false"
						class="h-[15.55rem] p-2 pb-3"
					/>
				</AnalyticsCard>

				<AnalyticsCard title="Database Connections">
					<LineChart
						type="time"
						title="Database Connections"
						:key="dbConnectionsData"
						:data="dbConnectionsData"
						unit="connections"
						:chartTheme="[$theme.colors.teal[500]]"
						:loading="$resources.infrastructureHealth.loading"
						:showCard="false"
						class="h-[15.55rem] p-2 pb-3"
					/>
				</AnalyticsCard>

				<AnalyticsCard title="Database IOPS">
					<LineChart
						type="time"
						title="Database IOPS"
						:key="dbIopsData"
						:data="dbIopsData"
						unit="IOPS"
						:chartTheme="[$theme.colors.green[500], $theme.colors.orange[500]]"
						:loading="$resources.infrastructureHealth.loading"
						:showCard="false"
						class="h-[15.55rem] p-2 pb-3"
					/>
				</AnalyticsCard>

				<AnalyticsCard title="Database Free Storage">
					<LineChart
						type="time"
						title="Database Free Storage"
						:key="dbFreeStorageData"
						:data="dbFreeStorageData"
						unit="GB"
						:chartTheme="[$theme.colors.cyan[500]]"
						:loading="$resources.infrastructureHealth.loading"
						:showCard="false"
						class="h-[15.55rem] p-2 pb-3"
					/>
				</AnalyticsCard>

				<AnalyticsCard class="sm:col-span-2" title="Responses by Status">
					<BarChart
						title="Responses by Status"
						:key="nginxStatusData"
						:data="nginxStatusData"
						unit="responses"
						:chartTheme="nginxStatusColors"
						:loading="$resources.infrastructureHealth.loading"
						:showCard="false"
						class="h-[15.55rem] p-2 pb-3"
					/>
				</AnalyticsCard>

				<AnalyticsCard title="5xx Errors">
					<LineChart
						type="time"
						title="5xx Errors"
						:key="nginx5xxData"
						:data="nginx5xxData"
						unit="errors"
						:chartTheme="[$theme.colors.red[500]]"
						:loading="$resources.infrastructureHealth.loading"
						:showCard="false"
						class="h-[15.55rem] p-2 pb-3"
					/>
				</AnalyticsCard>
			</div>
		</template>

		<div
			class="!mt-6 flex w-fit cursor-pointer space-x-2"
			@click="toggleAdvancedAnalytics"
		>
			<h2 class="text-lg font-semibold">Advanced Analytics</h2>
			<FeatherIcon
				class="h-5 w-5 text-gray-500 hover:text-gray-700"
				:name="showAdvancedAnalytics ? 'chevron-down' : 'chevron-right'"
			/>
		</div>

		<!-- Advanced Analytics -->
		<div
			v-if="showAdvancedAnalytics"
			class="grid grid-cols-1 gap-5 sm:grid-cols-2"
		>
			<AnalyticsCard title="Background Jobs">
				<LineChart
					type="time"
					title="Background Jobs"
					:key="jobCountData"
					:data="jobCountData"
					unit="jobs"
					:chartTheme="[$theme.colors.red[500]]"
					:loading="$resources.advancedAnalytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>

			<AnalyticsCard title="Background Jobs CPU Usage">
				<LineChart
					type="time"
					title="Background Jobs CPU Usage"
					:key="jobTimeData"
					:data="jobTimeData"
					unit="seconds"
					:chartTheme="[$theme.colors.blue[500]]"
					:loading="$resources.advancedAnalytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>

			<AnalyticsCard class="sm:col-span-2" title="Frequent Requests">
				<BarChart
					title="Request Count by Path"
					:key="requestCountByPathData"
					:data="requestCountByPathData"
					unit="requests"
					:chartTheme="requestChartColors"
					:loading="$resources.advancedAnalytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>

			<AnalyticsCard class="sm:col-span-2" title="Slowest Requests">
				<BarChart
					:key="requestDurationByPathData"
					:data="requestDurationByPathData"
					unit="seconds"
					:chartTheme="requestChartColors"
					:loading="$resources.advancedAnalytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>

			<AnalyticsCard
				class="sm:col-span-2"
				title="Individual Request Time (Average)"
			>
				<BarChart
					:key="averageRequestDurationByPathData"
					:data="averageRequestDurationByPathData"
					unit="seconds"
					:chartTheme="requestChartColors"
					:loading="$resources.advancedAnalytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>

			<AnalyticsCard class="sm:col-span-2" title="Frequent Background Jobs">
				<BarChart
					:key="backgroundJobCountByMethodData"
					:data="backgroundJobCountByMethodData"
					unit="jobs"
					:chartTheme="requestChartColors"
					:loading="$resources.advancedAnalytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>

			<AnalyticsCard class="sm:col-span-2" title="Slowest Background Jobs">
				<BarChart
					:key="backgroundJobDurationByMethodData"
					:data="backgroundJobDurationByMethodData"
					unit="seconds"
					:chartTheme="requestChartColors"
					:loading="$resources.advancedAnalytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>

			<AnalyticsCard
				class="sm:col-span-2"
				title="Individual Background Job Time (Average)"
			>
				<BarChart
					:key="averageBackgroundJobDurationByMethodData"
					:data="averageBackgroundJobDurationByMethodData"
					unit="seconds"
					:chartTheme="requestChartColors"
					:loading="$resources.advancedAnalytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>

			<AnalyticsCard class="sm:col-span-2" title="Frequent Slow Queries">
				<BarChart
					:key="slowLogsByCountData"
					:data="slowLogsByCountData"
					unit="queries"
					:chartTheme="requestChartColors"
					:loading="$resources.advancedAnalytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
				<template #action>
					<router-link
						class="text-base text-gray-600 hover:text-gray-700"
						:to="{ name: 'Site Performance Slow Queries' }"
					>
						Slow Queries Reports →
					</router-link>
				</template>
			</AnalyticsCard>

			<AnalyticsCard class="sm:col-span-2" title="Top Slow Queries">
				<BarChart
					:key="slowLogsByDurationData"
					:data="slowLogsByDurationData"
					unit="seconds"
					:chartTheme="requestChartColors"
					:loading="$resources.advancedAnalytics.loading"
					:showCard="false"
					class="h-[15.55rem] p-2 pb-3"
				/>
			</AnalyticsCard>
		</div>
	</div>
</template>

<script>
import dayjs from '../../utils/dayjs';
import LineChart from '@/components/charts/LineChart.vue';
import BarChart from '@/components/charts/BarChart.vue';
import SiteUptime from './SiteUptime.vue';
import AlertBanner from '../AlertBanner.vue';
import AnalyticsCard from './AnalyticsCard.vue';

export default {
	name: 'SiteAnalytics',
	props: ['name'],
	components: {
		BarChart,
		LineChart,
		SiteUptime,
		AlertBanner,
		AnalyticsCard
	},
	data() {
		return {
			duration: '24h',
			showAdvancedAnalytics: false,
			durationOptions: [
				{ label: 'Duration', value: null, disabled: true },
				{ label: '1 hour', value: '1h' },
				{ label: '6 hours', value: '6h' },
				{ label: '24 hours', value: '24h' },
				{ label: '7 days', value: '7d' },
				{ label: '15 days', value: '15d' }
			]
		};
	},
	resources: {
		analytics() {
			const localTimezone = dayjs.tz.guess();
			return {
				url: 'press.api.analytics.get',
				params: {
					name: this.name,
					timezone: localTimezone,
					duration: this.duration
				},
				auto: true
			};
		},
		advancedAnalytics() {
			const localTimezone = dayjs.tz.guess();
			return {
				url: 'press.api.analytics.get_advanced_analytics',
				params: {
					name: this.name,
					timezone: localTimezone,
					duration: this.duration
				},
				auto: this.showAdvancedAnalytics
			};
		},
		infrastructureHealth() {
			const localTimezone = dayjs.tz.guess();
			return {
				url: 'press.api.analytics.get_infrastructure_health',
				params: {
					name: this.name,
					timezone: localTimezone,
					duration: this.duration
				},
				// Press Admin on a CloudWatch site only: never fetched otherwise
				auto: this.canViewInfrastructureHealth
			};
		}
	},
	computed: {
		durationLabel() {
			return this.durationOptions.find(o => o.value === this.duration)?.label;
		},
		homepageUptimeData() {
			// the Elasticsearch path returns [], which SiteUptime can't handle
			let data = this.$resources.analytics.data?.homepage_uptime;
			return data?.length ? data : undefined;
		},
		usesCloudWatch() {
			return !!this.$resources.analytics.data?.uses_cloudwatch;
		},
		canViewInfrastructureHealth() {
			return (
				this.usesCloudWatch &&
				!!this.$resources.analytics.data?.can_view_infrastructure_health
			);
		},
		nginxStatusColors() {
			return [
				this.$theme.colors.green[500],
				this.$theme.colors.blue[500],
				this.$theme.colors.yellow[500],
				this.$theme.colors.red[500]
			];
		},
		serverCpuData() {
			return this.infrastructureSeries('server_cpu', 100);
		},
		serverMemoryData() {
			return this.infrastructureSeries('server_memory', 100);
		},
		serverDiskData() {
			return this.infrastructureSeries('server_disk', 100);
		},
		dbCpuData() {
			return this.infrastructureSeries('db_cpu', 100);
		},
		dbConnectionsData() {
			return this.infrastructureSeries('db_connections');
		},
		dbIopsData() {
			let read = this.toPoints('db_read_iops');
			let write = this.toPoints('db_write_iops');
			let datasets = [];
			if (read.length) datasets.push({ name: 'Read', dataset: read });
			if (write.length) datasets.push({ name: 'Write', dataset: write });
			return { datasets };
		},
		dbFreeStorageData() {
			// the API already reports this in GB
			return this.infrastructureSeries('db_free_storage');
		},
		nginxStatusData() {
			let status = this.$resources.infrastructureHealth.data?.nginx_status;
			if (!status?.datasets?.length) return;

			return status;
		},
		nginx5xxData() {
			return this.infrastructureSeries('nginx_5xx');
		},
		requestChartColors() {
			return [
				this.$theme.colors.green[500],
				this.$theme.colors.red[500],
				this.$theme.colors.yellow[500],
				this.$theme.colors.pink[500],
				this.$theme.colors.purple[500],
				this.$theme.colors.blue[500],
				this.$theme.colors.teal[500],
				this.$theme.colors.cyan[500],
				this.$theme.colors.gray[500],
				this.$theme.colors.orange[500]
			];
		},
		usageCounterData() {
			let data = this.$resources.analytics.data?.usage_counter;
			if (!data) return;

			let plan_limit = this.$resources.analytics.data?.plan_limit;

			return {
				datasets: [data.map(d => [+new Date(d.date), d.value / 1000000])],
				// daily limit marker
				markLine: {
					data: [
						{
							name: 'Daily Compute Limit',
							yAxis: plan_limit,
							label: {
								formatter: '{b}: {c} seconds',
								position: 'middle'
							},
							lineStyle: {
								color: '#f5222d'
							}
						}
					],
					symbol: ['none', 'none']
				}
			};
		},
		requestCountData() {
			let requestCount = this.$resources.analytics.data?.request_count;
			if (!requestCount) return;

			return {
				datasets: [requestCount.map(d => [+new Date(d.date), d.value])]
			};
		},
		requestCountByPathData() {
			let requestCountByPath =
				this.$resources.advancedAnalytics.data?.request_count_by_path;
			if (!requestCountByPath) return;

			return requestCountByPath;
		},
		requestDurationByPathData() {
			let requestDurationByPath =
				this.$resources.advancedAnalytics.data?.request_duration_by_path;
			if (!requestDurationByPath) return;

			return requestDurationByPath;
		},
		averageRequestDurationByPathData() {
			let averageRequestDurationByPath =
				this.$resources.advancedAnalytics.data
					?.average_request_duration_by_path;
			if (!averageRequestDurationByPath) return;

			return averageRequestDurationByPath;
		},
		backgroundJobCountByMethodData() {
			let backgroundJobCountByMethod =
				this.$resources.advancedAnalytics.data?.background_job_count_by_method;
			if (!backgroundJobCountByMethod) return;

			return backgroundJobCountByMethod;
		},
		backgroundJobDurationByMethodData() {
			let backgroundJobDurationByMethod =
				this.$resources.advancedAnalytics.data
					?.background_job_duration_by_method;
			if (!backgroundJobDurationByMethod) return;

			return backgroundJobDurationByMethod;
		},
		averageBackgroundJobDurationByMethodData() {
			let averageBackgroundJobDurationByMethod =
				this.$resources.advancedAnalytics.data
					?.average_background_job_duration_by_method;
			if (!averageBackgroundJobDurationByMethod) return;

			return averageBackgroundJobDurationByMethod;
		},
		slowLogsByCountData() {
			let slowLogsByCount =
				this.$resources.advancedAnalytics.data?.slow_logs_by_count;
			if (!slowLogsByCount) return;

			return slowLogsByCount;
		},
		slowLogsByDurationData() {
			let slowLogsByDuration =
				this.$resources.advancedAnalytics.data?.slow_logs_by_duration;
			if (!slowLogsByDuration) return;

			return slowLogsByDuration;
		},
		requestTimeData() {
			let requestCpuTime = this.$resources.analytics.data?.request_cpu_time;
			if (!requestCpuTime) return;

			return {
				datasets: [
					requestCpuTime.map(d => [+new Date(d.date), d.value / 1000000])
				]
			};
		},
		jobCountData() {
			let jobCount = this.$resources.advancedAnalytics.data?.job_count;
			if (!jobCount) return;

			return {
				datasets: [jobCount.map(d => [+new Date(d.date), d.value])]
			};
		},
		jobTimeData() {
			let jobCpuTime = this.$resources.advancedAnalytics.data?.job_cpu_time;
			if (!jobCpuTime) return;

			return {
				datasets: [jobCpuTime.map(d => [+new Date(d.date), d.value / 1000000])]
			};
		}
	},
	methods: {
		averageUptime(data) {
			const values = (data || [])
				.map(d => d.value)
				.filter(v => typeof v === 'number');
			if (!values.length) return '';
			const average = values.reduce((a, b) => a + b, 0) / values.length;
			return `${(average * 100).toFixed(1)}%`;
		},
		// [timestamp, value] pairs of a series, skipping missing (null) points
		toPoints(key) {
			let series = this.$resources.infrastructureHealth.data?.[key];
			if (!Array.isArray(series)) return [];

			return series
				.filter(d => d.value !== null && d.value !== undefined)
				.map(d => [+new Date(d.date), d.value]);
		},
		// Chart data for one series. Returns undefined (the chart shows "No data")
		// when the series is missing, empty or all null.
		infrastructureSeries(key, yMax) {
			let points = this.toPoints(key);
			if (!points.length) return;

			return { datasets: [points], yMax };
		},
		toggleAdvancedAnalytics() {
			this.showAdvancedAnalytics = !this.showAdvancedAnalytics;
		}
	}
};
</script>

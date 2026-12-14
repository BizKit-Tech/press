<template>
	<div
		v-if="!data?.length || data[0].date === undefined"
		class="flex h-5/6 items-center justify-center"
	>
		<div class="text-base text-gray-700">No data</div>
	</div>
	<div v-else class="flex flex-col px-3 pt-5">
		<div v-for="type in uptimeTypes" :key="type.key" class="flex h-32 gap-0.5">
			<div
				v-for="d in data"
				:key="d.date"
				class="min-w-0 flex-1 rounded-sm"
				:class="barColor(d[type.key])"
				:title="
					typeof d[type.key] === 'number'
						? `${formatDate(d.date)} | Uptime: ${(d[type.key] * 100).toFixed(2)}%`
						: ''
				"
			></div>
		</div>
		<div class="mt-2 flex justify-between text-sm text-gray-600">
			<span>{{ durationLabel ? `${durationLabel} ago` : '' }}</span>
			<span>Now</span>
		</div>
		<div class="mt-3 flex gap-4 text-base text-gray-700">
			<div
				v-for="item in legend"
				:key="item.label"
				class="flex items-center gap-1.5"
			>
				<span class="h-3 w-3 rounded-sm" :class="item.color"></span>
				{{ item.label }}
			</div>
		</div>
	</div>
</template>

<script>
import { DateTime } from 'luxon';
export default {
	name: 'SiteUptime',
	props: ['data', 'loading', 'durationLabel'],
	data() {
		return {
			legend: [
				{ label: 'Up', color: 'bg-green-500' },
				{ label: 'Partly up', color: 'bg-amber-500' },
				{ label: 'Down', color: 'bg-red-500' }
			]
		};
	},
	computed: {
		uptimeTypes() {
			return [{ key: 'value', label: 'Web' }];
		}
	},
	methods: {
		barColor(value) {
			if (typeof value !== 'number') return 'bg-gray-100';
			if (value === 1) return 'bg-green-500';
			if (value === 0) return 'bg-red-500';
			return 'bg-amber-500';
		},
		formatDate(date) {
			return DateTime.fromSQL(date).toLocaleString(DateTime.DATETIME_FULL);
		}
	}
};
</script>

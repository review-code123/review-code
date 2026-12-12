package com.farmmachine.client.ui.map

import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.farmmachine.client.R
import com.farmmachine.client.data.model.PathPoint




class PathPointAdapter : ListAdapter<PathPoint, PathPointAdapter.PathPointViewHolder>(PathPointDiffCallback()) {

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): PathPointViewHolder {
        val view = LayoutInflater.from(parent.context)
            .inflate(R.layout.item_path_point, parent, false)
        return PathPointViewHolder(view)
    }

    override fun onBindViewHolder(holder: PathPointViewHolder, position: Int) {
        holder.bind(getItem(position))
    }

    class PathPointViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        private val tvPointIndex: TextView = itemView.findViewById(R.id.tv_point_index)
        private val tvLongitude: TextView = itemView.findViewById(R.id.tv_longitude)
        private val tvLatitude: TextView = itemView.findViewById(R.id.tv_latitude)

        fun bind(pathPoint: PathPoint) {
            tvPointIndex.text = (pathPoint.index + 1).toString()
            tvLongitude.text = String.format("%.6f", pathPoint.longitude)
            tvLatitude.text = String.format("%.6f", pathPoint.latitude)
        }
    }

    class PathPointDiffCallback : DiffUtil.ItemCallback<PathPoint>() {
        override fun areItemsTheSame(oldItem: PathPoint, newItem: PathPoint): Boolean {
            return oldItem.index == newItem.index
        }

        override fun areContentsTheSame(oldItem: PathPoint, newItem: PathPoint): Boolean {
            return oldItem == newItem
        }
    }
}
